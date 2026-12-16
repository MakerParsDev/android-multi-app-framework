#!/usr/bin/env python3
"""Read-only checks for the Android OAuth identity of a Play-generated APK."""

from __future__ import annotations

import re


def fingerprint(value: str, length: int) -> str:
    if not isinstance(value, str):
        raise ValueError("missing certificate fingerprint")
    result = value.replace(":", "").lower()
    if not re.fullmatch(r"[0-9a-f]{%d}" % length, result):
        raise ValueError("invalid certificate fingerprint")
    return result


def parse_verified_signers(output: str) -> set[tuple[str, str]]:
    """Extract application certificates after apksigner verified all SDKs.

    A v3/v3.1 rotated APK can contain different certificates for disjoint
    Android SDK ranges. Ignore source stamps; reject ambiguous signer sets.
    """
    pattern = re.compile(
        r"^(Signer #\d+|V3\.[012] Signer:)(?: \(minSdkVersion=(\d+), "
        r"maxSdkVersion=(\d+)\))? certificate SHA-(1|256) digest:"
        r"[ \t]*([0-9a-fA-F:]+)[ \t]*$"
    )
    groups: dict[tuple[str, str, str], dict[str, str]] = {}
    for line in output.splitlines():
        if not re.search(r"certificate SHA-(?:1|256) digest:", line):
            continue
        if line.startswith("Source Stamp Signer"):
            continue
        match = pattern.fullmatch(line)
        if not match:
            raise ValueError("unrecognized APK signer certificate output")
        label, minimum, maximum, kind, value = match.groups()
        key = (label, minimum, maximum)
        if kind in groups.setdefault(key, {}):
            raise ValueError("duplicate APK signer certificate digest")
        groups[key][kind] = fingerprint(value, 40 if kind == "1" else 64)
    if not groups or any(set(hashes) != {"1", "256"} for hashes in groups.values()):
        raise ValueError("missing verified APK signer SHA-1 or SHA-256")
    if len(groups) > 1:
        ranges = []
        for label, minimum, maximum in groups:
            if not label.startswith("V3.") or not minimum or not maximum:
                raise ValueError("ambiguous APK signer set")
            low, high = int(minimum), int(maximum)
            if low < 1 or high < low:
                raise ValueError("invalid APK signer SDK range")
            ranges.append((low, high))
        ranges.sort()
        if any(right[0] != left[1] + 1 for left, right in zip(ranges, ranges[1:])):
            raise ValueError("overlapping or incomplete APK signer SDK ranges")
    return {(hashes["1"], hashes["256"]) for hashes in groups.values()}


def parse_verified_signer(output: str) -> tuple[str, str]:
    """Single-certificate helper for callers that require exactly one signer."""
    signers = parse_verified_signers(output)
    if len(signers) != 1:
        raise ValueError("expected exactly one verified APK signing certificate")
    return next(iter(signers))


def play_signer_groups(metadata: dict) -> dict[str, dict]:
    groups = metadata.get("generatedApks")
    if not isinstance(groups, list) or not groups:
        raise ValueError("missing Play signing-key groups")
    result = {}
    for group in groups:
        if not isinstance(group, dict):
            raise ValueError("invalid Play signing-key group")
        digest = fingerprint(group.get("certificateSha256Hash", ""), 64)
        if digest in result:
            raise ValueError("duplicate Play signing-key group")
        result[digest] = group
    return result


def select_signer_apks(metadata: dict) -> list[tuple[str, str]]:
    """Select one application APK per key, never a config split or recovery APK."""
    selected = []
    used = set()
    for digest, group in play_signer_groups(metadata).items():
        universal = group.get("generatedUniversalApk") or {}
        if not isinstance(universal, dict):
            raise ValueError("invalid universal APK metadata")
        download_id = universal.get("downloadId")
        if not download_id:
            candidates = group.get("generatedStandaloneApks", [])
            if not candidates:
                candidates = [
                    apk for apk in group.get("generatedSplitApks", [])
                    if apk.get("moduleName") == "base" and not apk.get("splitId")
                ]
            download_id = next(
                (apk.get("downloadId") for apk in candidates if apk.get("downloadId")), None
            )
        if not isinstance(download_id, str) or not download_id or download_id in used:
            raise ValueError("missing or reused application APK for Play signing-key group")
        used.add(download_id)
        selected.append((digest, download_id))
    return selected


def validate_play_signer_groups(metadata: dict, verified: str | set[str]) -> None:
    """Fail closed if any Play signing-key group lacks verified APK coverage."""
    values = {verified} if isinstance(verified, str) else verified
    if set(play_signer_groups(metadata)) != {fingerprint(v, 64) for v in values}:
        raise ValueError("Play signing-key groups require additional APK verification")


def validate_android_oauth(
    config: dict, certificates: dict, *, package: str,
    project_id: str, app_id: str, web_client_id: str,
    sha1: str, sha256: str,
) -> None:
    """Check exact live Firebase app, registered signer and Android OAuth client."""
    sha1 = fingerprint(sha1, 40)
    sha256 = fingerprint(sha256, 64)
    if config.get("project_info", {}).get("project_id") != project_id:
        raise ValueError("Firebase OAuth project mismatch")
    clients = [
        c for c in config.get("client", [])
        if c.get("client_info", {}).get("android_client_info", {}).get("package_name") == package
    ]
    if len(clients) != 1:
        raise ValueError("expected one matching Firebase Android client")
    client = clients[0]
    if client.get("client_info", {}).get("mobilesdk_app_id") != app_id:
        raise ValueError("Firebase OAuth app identity mismatch")
    if config.get("ci_placeholder"):
        raise ValueError("CI placeholder is not live Firebase configuration")
    certs = certificates.get("certificates", [])
    registered = {
        (c.get("certType"), fingerprint(c.get("shaHash", ""), length))
        for c in certs
        for kind, length in (("SHA_1", 40), ("SHA_256", 64))
        if c.get("certType") == kind
    }
    if ("SHA_1", sha1) not in registered:
        raise ValueError("Play signing SHA-1 is missing from Firebase")
    if ("SHA_256", sha256) not in registered:
        raise ValueError("Play signing SHA-256 is missing from Firebase")
    oauth = client.get("oauth_client", [])
    if not web_client_id or not any(
        c.get("client_type") == 3 and c.get("client_id") == web_client_id
        for c in oauth
    ):
        raise ValueError("APK web OAuth client does not match Firebase Android client")
    if not any(
        c.get("client_type") == 1
        and bool(c.get("client_id"))
        and c.get("android_info", {}).get("package_name") == package
        and fingerprint(c.get("android_info", {}).get("certificate_hash", ""), 40) == sha1
        for c in oauth
    ):
        raise ValueError("matching Android OAuth client is missing for Play signer")
