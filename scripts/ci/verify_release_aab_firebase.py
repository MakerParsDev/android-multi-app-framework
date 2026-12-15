#!/usr/bin/env python3
"""Fail before Play upload if a release AAB has unsafe Firebase resource overrides.

This audits the exact built AAB via Google's pinned bundletool. No network,
credentials, artifact mutations or Firebase API access are needed by this script.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

from verify_play_generated_apk import FIREBASE_FIELDS, validate_firebase_resources

from compiled_ad_resources import AD_RESOURCE_FIELDS, expected_ad_resources, validate_ad_resources

ROOT = Path(__file__).resolve().parents[2]
BUNDLETOOL_SHA256 = "378b5434cd1378bef6b2bc527b8c7f0ff2584b273830335bce54d6d0813c8584"
HEADER = re.compile(r"^\s*0x[0-9a-fA-F]+\s+-\s+(.+?)\s*$")
STRING = re.compile(r"string/([A-Za-z0-9_]+)$")
DEFAULT = re.compile(r'^\s*\(default\)\s+-\s+\[STR\]\s+("(?:\\.|[^"\\])*")\s*$')
LOCALE = re.compile(r'^\s*locale:\s*"([^"]+)"\s+-\s+\[STR\]\s+("(?:\\.|[^"\\])*")\s*$')


def parse_bundle_resources(output: str, fields=FIREBASE_FIELDS) -> dict[str, list[tuple[str, str | None]]]:
    """Preserve all Firebase resource configurations, rejecting unknown variants."""
    records: dict[str, list[tuple[str, str | None]]] = {}
    current: str | None = None
    for line in output.splitlines():
        header = HEADER.fullmatch(line)
        if header:
            name = STRING.fullmatch(header.group(1))
            current = name.group(1) if name and name.group(1) in fields else None
            if current:
                records.setdefault(current, [])
            continue
        if current is None or not line.strip():
            continue
        default = DEFAULT.fullmatch(line)
        localized = LOCALE.fullmatch(line)
        if default or localized:
            config = "" if default else localized.group(1)
            raw = (default or localized).group(1)
            try:
                value = json.loads(raw)
            except json.JSONDecodeError:
                value = None
            records[current].append((config, value))
        elif " - [" in line:
            records[current].append(("unknown", None))
    for field, entries in records.items():
        if not entries:
            entries.append(("unknown", None))
    return records


def check_bundletool(jar: Path) -> None:
    if not jar.is_file():
        raise ValueError("pinned bundletool jar is missing")
    digest = hashlib.sha256(jar.read_bytes()).hexdigest()
    if digest != BUNDLETOOL_SHA256:
        raise ValueError("bundletool SHA-256 mismatch")


def inspect_release_aab(jar: Path, aab: Path, expected: dict,
                        expected_ads: dict[str, str] | None = None) -> None:
    if not aab.is_file() or aab.suffix != ".aab":
        raise ValueError("exact release AAB is missing")
    try:
        proc = subprocess.run(
            ["java", "-jar", str(jar), "dump", "resources",
             "--bundle=" + str(aab), "--values"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            check=False, timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("bundletool could not inspect release AAB") from exc
    if proc.returncode:
        # Never echo raw bundle resources, signing credentials or API-key strings.
        raise ValueError("bundletool AAB resource dump failed")
    if expected_ads is not None:
        validate_ad_resources(parse_bundle_resources(proc.stdout, AD_RESOURCE_FIELDS), expected_ads)
    validate_firebase_resources(parse_bundle_resources(proc.stdout), expected)


def parse_flavors(value: str) -> list[str]:
    flavors = [v.strip() for v in value.split(",")]
    if not flavors or any(not re.fullmatch(r"[a-z][a-z0-9_]*", v) for v in flavors):
        raise ValueError("invalid or empty release flavor list")
    if len(flavors) != len(set(flavors)):
        raise ValueError("duplicate release flavor")
    return flavors


def audit_flavors(jar: Path, flavors: str, bundle_root: Path,
                  config_path: Path = ROOT / "config/firebase-apps.json",
                  catalog_path: Path | None = None) -> int:
    check_bundletool(jar)
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Firebase app inventory unavailable") from exc
    count = 0
    for flavor in parse_flavors(flavors):
        expected = config.get(flavor)
        if not isinstance(expected, dict) or not expected.get("appId") or not expected.get("projectId"):
            raise ValueError("missing authorized Firebase mapping for release flavor " + flavor)
        candidates = list((bundle_root / (flavor + "Release")).glob("*.aab"))
        if len(candidates) != 1:
            raise ValueError("expected exactly one AAB for release flavor " + flavor)
        ads = expected_ad_resources(flavor, catalog_path) if catalog_path is not None else None
        inspect_release_aab(jar, candidates[0], expected, ads)
        print("PASS: pre-upload AAB Firebase resources for " + flavor)
        count += 1
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--flavors", required=True)
    parser.add_argument("--bundletool", type=Path, required=True)
    parser.add_argument("--bundle-root", type=Path,
                        default=ROOT / "app/build/outputs/bundle")
    args = parser.parse_args()
    try:
        count = audit_flavors(args.bundletool, args.flavors, args.bundle_root,
                             catalog_path=ROOT / ".ci/apps.json")
    except ValueError as exc:
        print("FAIL: " + str(exc), file=sys.stderr)
        return 1
    print(f"PASS: {count} release AAB(s) checked before Play submission")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
