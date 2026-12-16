#!/usr/bin/env python3
"""Read-only verification of Play-signed APKs and nonlocalized Firebase resources.

A successful publisher upload is not proof of Play approval or device delivery.
This audit runs *after* Google Play generates APKs. It never creates an edit,
changes a track, installs an APK, or logs credentials and API-key values.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import quote

from verify_play_console_access import (
    load_service_account_value,
    read_flavors,
    try_read_from_dotenv,
)

from compiled_ad_resources import AD_RESOURCE_FIELDS, expected_ad_resources, validate_ad_resources
from verify_play_android_oauth import (
    parse_verified_signers, select_signer_apks, validate_play_signer_groups,
    validate_android_oauth,
)

ROOT = Path(__file__).resolve().parents[2]
FIREBASE_FIELDS = (
    "google_app_id", "project_id", "gcm_defaultSenderId", "google_api_key",
    "google_storage_bucket", "firebase_database_url", "admob_app_id", "web_client_id",
)
MANDATORY = frozenset(("google_app_id", "project_id", "gcm_defaultSenderId", "google_api_key", "web_client_id"))
RESOURCE_LINE = re.compile(r"^\s*resource 0x[0-9a-fA-F]+ string/([A-Za-z0-9_]+)(?:\s|$)")
CONFIG_VALUE_LINE = re.compile(r"^\s*\(([^)]*)\)\s+(.+)$")
QUOTED_STRING = re.compile(r'^"([^"]*)"$')
API_KEY_PATTERN = re.compile(r"AIza[A-Za-z0-9_-]{35}\Z")
WEB_CLIENT_PATTERN = re.compile(r"[0-9]+-[A-Za-z0-9_-]+\.apps\.googleusercontent\.com\Z")
MAX_APK_BYTES = 150 * 1024 * 1024


def parse_resources(output: str, fields=FIREBASE_FIELDS) -> dict[str, list[tuple[str, str | None]]]:
    """Track each resource configuration, even non-string references (fail closed)."""
    records: dict[str, list[tuple[str, str | None]]] = {}
    current: str | None = None
    for line in output.splitlines():
        if line.lstrip().startswith("resource "):
            match = RESOURCE_LINE.match(line)
            current = match.group(1) if match and match.group(1) in fields else None
            if current is not None:
                records.setdefault(current, [])
            continue
        if current:
            configuration = CONFIG_VALUE_LINE.match(line)
            if configuration:
                value = QUOTED_STRING.fullmatch(configuration.group(2))
                records[current].append((
                    configuration.group(1),
                    value.group(1) if value else None,
                ))
    return records


def validate_firebase_resources(records: dict[str, list[tuple[str, str | None]]],
                                expected: dict) -> dict[str, str]:
    """Reject any localized override, ambiguous default, or wrong Firebase app."""
    app_id = expected["appId"]
    project_id = expected["projectId"]
    sender = app_id.split(":")[1]
    expected_values = {"google_app_id": app_id, "project_id": project_id,
                       "gcm_defaultSenderId": sender}
    result: dict[str, str] = {}
    for field in FIREBASE_FIELDS:
        values = records.get(field, [])
        if not values:
            if field in MANDATORY:
                raise ValueError(f"missing required Firebase resource: {field}")
            result[field] = "absent (optional)"
            continue
        default = [value for locale, value in values if not locale]
        if len(default) != 1:
            raise ValueError(f"Firebase resource has no unique default: {field}")
        if len(values) != 1:
            raise ValueError(f"localized or duplicated Firebase resource: {field}")
        actual = default[0]
        if actual is None:
            raise ValueError(f"unsupported Firebase resource value: {field}")
        if field in expected_values and actual != expected_values[field]:
            raise ValueError(f"Firebase resource does not match project configuration: {field}")
        if field == "google_api_key" and not API_KEY_PATTERN.fullmatch(actual):
            raise ValueError("Firebase Android API-key resource is missing/invalid")
        if field == "web_client_id" and not WEB_CLIENT_PATTERN.fullmatch(actual):
            raise ValueError("Google sign-in web client resource is missing/invalid")
        result[field] = "verified"
    return result


def read_toolchain_sdk_values(config_file: Path) -> tuple[int, int]:
    """Use the same build-time Gradle toolchain properties as the release AAB."""
    keys = ("toolchain.android.minSdk", "toolchain.android.targetSdk")
    values: dict[str, int] = {}
    for line in config_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "!")) or "=" not in line:
            continue
        key, raw = (part.strip() for part in line.split("=", 1))
        if key not in keys:
            continue
        if key in values or not raw.isdecimal() or int(raw) < 1:
            raise ValueError("invalid or duplicated Android SDK build setting")
        values[key] = int(raw)
    if len(values) != len(keys):
        raise ValueError("missing required Android SDK build setting")
    min_sdk, target_sdk = (values[key] for key in keys)
    if min_sdk > target_sdk:
        raise ValueError("Android minSdk exceeds targetSdk in build settings")
    return min_sdk, target_sdk


def parse_manifest_badging(output: str) -> dict[str, str | int]:
    """Fail closed on absent, duplicated or malformed aapt2 package/SDK fields."""
    lines = output.splitlines()
    package_lines = [line for line in lines if line.startswith("package:")]
    if len(package_lines) != 1:
        raise ValueError("APK manifest missing or duplicated package metadata")
    package_match = re.match(
        r"^package: name='([a-zA-Z0-9_.]+)' versionCode='([0-9]+)'(?:\s|$)",
        package_lines[0],
    )
    if not package_match or int(package_match.group(2)) < 1:
        raise ValueError("APK manifest has invalid package/versionCode")

    def sdk_value(names: tuple[str, ...]) -> int:
        entries = [line for line in lines if any(line.startswith(n + ":") for n in names)]
        if len(entries) != 1:
            raise ValueError("APK manifest missing or duplicated SDK field")
        match = re.fullmatch(r"[A-Za-z]+:'([0-9]+)'", entries[0])
        if not match or int(match.group(1)) < 1:
            raise ValueError("APK manifest has invalid SDK field")
        return int(match.group(1))

    return {
        "packageName": package_match.group(1),
        "versionCode": int(package_match.group(2)),
        "minSdk": sdk_value(("minSdkVersion", "sdkVersion")),
        "targetSdk": sdk_value(("targetSdkVersion",)),
    }


def validate_manifest_badging(
    output: str, expected_package: str, expected_version_code: int,
    expected_min_sdk: int, expected_target_sdk: int,
) -> dict[str, str | int]:
    metadata = parse_manifest_badging(output)
    expected = {
        "packageName": expected_package,
        "versionCode": expected_version_code,
        "minSdk": expected_min_sdk,
        "targetSdk": expected_target_sdk,
    }
    for field, wanted in expected.items():
        if metadata[field] != wanted:
            raise ValueError(f"Play APK manifest {field} does not match release build metadata")
    return metadata


def audit_manifest(
    apk_file: Path, aapt2: str, package: str, version_code: int,
    min_sdk: int, target_sdk: int,
) -> dict[str, str | int]:
    proc = subprocess.run(
        [aapt2, "dump", "badging", str(apk_file)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, check=False,
    )
    if proc.returncode:
        raise ValueError("APK package metadata could not be decoded by aapt2")
    return validate_manifest_badging(
        proc.stdout, package, version_code, min_sdk, target_sdk,
    )


def find_aapt2(explicit: str | None) -> str:
    if explicit:
        if not Path(explicit).is_file() and not shutil.which(explicit):
            raise ValueError("aapt2 executable not found")
        return explicit
    on_path = shutil.which("aapt2")
    if on_path:
        return on_path
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if sdk:
        found = sorted((Path(sdk) / "build-tools").glob("*/aapt2"))
        if found:
            return str(found[-1])
    raise ValueError("aapt2 is unavailable; set --aapt2 or ANDROID_HOME")


def read_apk_resources(apk_file: Path, aapt2: str) -> str:
    proc = subprocess.run(
        [aapt2, "dump", "resources", str(apk_file)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, check=False,
    )
    if proc.returncode:
        raise ValueError("Android resource table could not be decoded by aapt2")
    return proc.stdout


def audit_apk(apk_file: Path, aapt2: str, expected: dict,
              expected_ads: dict[str, str] | None = None) -> dict[str, str]:
    output = read_apk_resources(apk_file, aapt2)
    if expected_ads is not None:
        validate_ad_resources(parse_resources(output, AD_RESOURCE_FIELDS), expected_ads)
    return validate_firebase_resources(parse_resources(output), expected)


def audit_live_android_oauth(apk_file: Path, aapt2: str, expected: dict,
                             package: str, expected_signer: str) -> str:
    """Run only in protected live acceptance; never use CI placeholders."""
    raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON", "")
    if not raw.strip():
        raise ValueError("Firebase OAuth verification credentials unavailable")
    try:
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account

        account = json.loads(raw)
        credentials = service_account.Credentials.from_service_account_info(
            account, scopes=["https://www.googleapis.com/auth/cloud-platform"],
        )
    except Exception:
        raise ValueError("Firebase OAuth verification credentials invalid") from None

    apksigner = Path(aapt2).resolve().with_name(
        "apksigner.bat" if os.name == "nt" else "apksigner"
    )
    if not apksigner.is_file():
        raise ValueError("apksigner unavailable beside the selected aapt2")
    proc = subprocess.run(
        [str(apksigner), "verify", "--print-certs", str(apk_file)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, check=False,
    )
    if proc.returncode:
        raise ValueError("Play APK signature verification failed")
    signers = parse_verified_signers(proc.stdout)
    if expected_signer not in {sha256 for _, sha256 in signers}:
        raise ValueError("APK signer does not match its Play signing-key group")
    records = parse_resources(read_apk_resources(apk_file, aapt2))
    validate_firebase_resources(records, expected)
    web_client_id = records["web_client_id"][0][1]

    project = quote(expected["projectId"], safe="")
    app = quote(expected["appId"], safe="")
    url = f"https://firebase.googleapis.com/v1beta1/projects/{project}/androidApps/{app}"
    try:
        with AuthorizedSession(credentials) as session:
            certs = session.get(url + "/sha", timeout=30)
            config = session.get(url + "/config", timeout=30)
            certs.raise_for_status()
            config.raise_for_status()
            certificate_data = certs.json()
            config_data = json.loads(base64.b64decode(
                config.json()["configFileContents"], validate=True
            ))
    except Exception:
        raise ValueError("live Firebase OAuth configuration could not be read") from None
    for sha1, sha256 in sorted(signers):
        validate_android_oauth(
            config_data, certificate_data, package=package,
            project_id=expected["projectId"], app_id=expected["appId"],
            web_client_id=web_client_id, sha1=sha1, sha256=sha256,
        )
    return expected_signer


def choose_universal(metadata: dict) -> str:
    groups = metadata.get("generatedApks")
    if not isinstance(groups, list):
        raise ValueError("invalid generated APK metadata")
    ids = [str(group["generatedUniversalApk"]["downloadId"])
           for group in groups
           if isinstance(group, dict)
           and isinstance(group.get("generatedUniversalApk"), dict)
           and group["generatedUniversalApk"].get("downloadId")]
    if len(ids) != 1:
        raise ValueError("expected exactly one Play-generated universal signed APK")
    return ids[0]


def signed_apk_media_url(base: str, download_id: str) -> str:
    # Google returns an empty 204-style response without alt=media.
    return f"{base}/downloads/{quote(download_id, safe='')}:download?alt=media"


def download_play_signed_apk(package: str, version_code: int, destination: Path,
                             service_account: dict, *, all_signers: bool = False
                             ) -> tuple[dict, list[tuple[str | None, Path]]]:
    """Use GET-only Google Play API operations, with no stateful edits."""
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account as google_service_account

    credentials = google_service_account.Credentials.from_service_account_info(
        service_account, scopes=["https://www.googleapis.com/auth/androidpublisher"],
    )
    session = AuthorizedSession(credentials)
    base = ("https://androidpublisher.googleapis.com/androidpublisher/v3/applications/"
            f"{quote(package, safe='')}/generatedApks/{version_code}")
    try:
        response = session.get(base, timeout=60)
        response.raise_for_status()
        metadata = response.json()
        selections = select_signer_apks(metadata) if all_signers else [
            (None, choose_universal(metadata))
        ]
        downloaded = []
        for index, (expected_signer, download_id) in enumerate(selections):
            path = destination if index == 0 else destination.with_name(
                f"play-signed-{index}.apk"
            )
            with session.get(
                signed_apk_media_url(base, download_id),
                timeout=180, stream=True,
            ) as response:
                response.raise_for_status()
                length = 0
                with path.open("wb") as f:
                    for block in response.iter_content(chunk_size=1024 * 1024):
                        length += len(block)
                        if length > MAX_APK_BYTES:
                            raise ValueError("downloaded APK exceeded the size cap")
                        f.write(block)
                if length == 0:
                    raise ValueError("Google Play returned an empty APK")
            downloaded.append((expected_signer, path))
        return metadata, downloaded
    finally:
        session.close()


def read_play_version_code(properties_file: Path, flavor: str) -> int:
    """Read the exact versionCode produced by the signed release build."""
    target = f"{flavor}.versionCode"
    matches = []
    for line in properties_file.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        if key.strip() == target:
            matches.append(value.strip())
    if len(matches) != 1 or not matches[0].isdigit() or int(matches[0]) < 1:
        raise ValueError("missing/duplicate/invalid published flavor versionCode")
    return int(matches[0])


def apk_sha256(apk_file: Path) -> str:
    digest = hashlib.sha256()
    with apk_file.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main(argv: list[str] | None = None) -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--flavor", required=True, help="Known Android app flavor")
    version = cli.add_mutually_exclusive_group()
    version.add_argument("--version-code", type=int, help="Exact Play versionCode")
    version.add_argument("--versions-file", type=Path,
                         help="Build-time app-versions.properties for the exact signed AAB")
    cli.add_argument("--apk", type=Path, help="Read-only offline APK audit; skips Play API")
    cli.add_argument("--aapt2", help="Path to Android build-tools aapt2")
    cli.add_argument("--require-android-oauth", action="store_true",
                     help="Require live Firebase registration for the exact Play APK signer")
    args = cli.parse_args(argv)
    try:
        signer_digests = []
        if args.require_android_oauth and args.apk:
            raise ValueError("live Android OAuth acceptance requires Play API mode")
        catalog = read_flavors(ROOT / "buildSrc/src/main/kotlin/FlavorConfig.kt")
        if args.flavor not in catalog:
            raise ValueError("unknown flavor")
        expected = json.loads((ROOT / "config/firebase-apps.json").read_text())
        if args.flavor not in expected:
            raise ValueError("flavor has no expected Firebase configuration")
        ads = expected_ad_resources(args.flavor)
        aapt2 = find_aapt2(args.aapt2)
        version_code = args.version_code
        if args.versions_file:
            version_code = read_play_version_code(args.versions_file, args.flavor)
        # Offline checks default to the current source flavor version; callers
        # auditing a historical APK must supply its exact --version-code.
        if args.apk and version_code is None:
            version_code = read_play_version_code(ROOT / "app-versions.properties", args.flavor)
        min_sdk, target_sdk = read_toolchain_sdk_values(ROOT / "gradle.properties")
        package_name = catalog[args.flavor].package_name
        if args.apk:
            if not args.apk.is_file():
                raise ValueError("APK file does not exist")
            result = audit_apk(args.apk, aapt2, expected[args.flavor], ads)
            manifest = audit_manifest(
                args.apk, aapt2, package_name, version_code, min_sdk, target_sdk,
            )
            digest = apk_sha256(args.apk)
        else:
            if not version_code or version_code < 1:
                raise ValueError("positive --version-code or --versions-file required for Play API mode")
            credential = (os.environ.get("PLAY_SERVICE_ACCOUNT_JSON")
                          or try_read_from_dotenv(ROOT))
            account = load_service_account_value(credential)
            with tempfile.TemporaryDirectory(prefix="play-apk-audit-") as temp:
                apk_file = Path(temp) / "play-signed.apk"
                metadata, downloaded = download_play_signed_apk(
                    package_name, version_code, apk_file, account,
                    all_signers=args.require_android_oauth,
                )
                verified = set()
                for signer, candidate in downloaded:
                    result = audit_apk(candidate, aapt2, expected[args.flavor], ads)
                    manifest = audit_manifest(
                        candidate, aapt2, package_name, version_code, min_sdk, target_sdk,
                    )
                    candidate_digest = apk_sha256(candidate)
                    if candidate == apk_file:
                        digest = candidate_digest
                    if args.require_android_oauth:
                        verified.add(audit_live_android_oauth(
                            candidate, aapt2, expected[args.flavor], package_name, signer,
                        ))
                        signer_digests.append(candidate_digest)
                if args.require_android_oauth:
                    validate_play_signer_groups(metadata, verified)
        # Do not print raw API-key / auth-token / Firebase secret values.
        print(json.dumps({"status": "PASS", "flavor": args.flavor,
                          "versionCode": version_code,
                          "apkSha256": digest, "firebaseResources": result,
                          "admobResources": {field: "verified" for field in ads},
                          "manifest": manifest,
                          "androidOAuth": "verified" if args.require_android_oauth else "not checked",
                          "oauthVerifiedApkSha256": signer_digests},
                         sort_keys=True))
        return 0
    except ValueError as error:
        # All ValueErrors above are authored with safe, non-secret messages.
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    except Exception:  # noqa: BLE001
        # Authentication / HTTP exception bodies may include credentials.
        print("FAIL: Play APK verification could not complete; inspect access "
              "and connectivity without logging credentials", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
