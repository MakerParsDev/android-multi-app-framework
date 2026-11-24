#!/usr/bin/env python3
"""Require exactly one passing JUnit testcase per retained device regression."""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

AUTH_CLASS = "com.parsfilo.contentapp.feature.auth.ui.AuthLargeTextAccessibilityTest"
OTHER_APPS_CLASS = (
    "com.parsfilo.contentapp.feature.otherapps.ui.OtherAppsDecorativeIconAccessibilityTest"
)
REQUIRED = {
    "auth": [
        (AUTH_CLASS, "messagesSignInRemainsReachableInShortWindowAtTwoHundredPercentText"),
        (AUTH_CLASS, "subscriptionSignInRemainsReachableInShortWindowAtTwoHundredPercentText"),
    ],
    "otherapps": [
        (OTHER_APPS_CLASS, "appIconDoesNotRepeatVisibleTitleWhileInstallRemainsNamedAndActionable"),
    ],
    "yasin": [
        ("com.parsfilo.contentapp.ui.YasinReaderActionsDeviceTest", "jumpToVerseTwelveAndSavePlaceFromReaderTools"),
    ],
    "vakia": [
        ("com.parsfilo.contentapp.ui.ContentReaderRotationRegressionTest", "lastVerseRemainsReachableAcrossRepeatedOrientationChanges"),
        ("com.parsfilo.contentapp.ui.ContentReaderRotationRegressionTest", "localizedArabicKeyboardDigitsCanJumpToLastVerse"),
    ],
    "app": [
        ("com.parsfilo.contentapp.AppLaunchSmokeTest", "appLaunch_showsRootComposable"),
        ("com.parsfilo.contentapp.SimpleInteractionSmokeTest", "recreate_keepsRootComposableAvailable"),
    ],
}


def verify_required_tests(report_root: Path, required: list[tuple[str, str]]) -> int:
    reports = sorted(report_root.rglob("TEST-*.xml"))
    if not reports or not required:
        raise ValueError(f"Missing device JUnit evidence under {report_root}")
    matches = {key: [] for key in required}
    for report in reports:
        try:
            tree = ET.parse(report)
        except (ET.ParseError, OSError) as exc:
            raise ValueError(f"Unreadable JUnit XML: {report}: {exc}") from exc
        if tree.getroot().tag not in {"testsuite", "testsuites"}:
            raise ValueError(f"Not a JUnit XML report: {report}")
        for suite in tree.iter("testsuite"):
            if any(int(suite.get(marker, "0")) != 0 for marker in ("errors", "failures")):
                raise ValueError(f"JUnit suite reported failures/errors: {report}")
        for case in tree.iter("testcase"):
            if case.find("failure") is not None or case.find("error") is not None:
                raise ValueError(f"Failed device testcase: {report}: {case.get('name')}")
            key = (case.get("classname"), case.get("name"))
            if key in matches:
                matches[key].append((report, case))
    for key, cases in matches.items():
        if len(cases) != 1:
            raise ValueError(f"Expected exactly one {'.'.join(key)}; found {len(cases)}")
        report, case = cases[0]
        if case.find("skipped") is not None:
            raise ValueError(f"Required device testcase skipped: {report}: {'.'.join(key)}")
    return len(matches)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=REQUIRED)
    parser.add_argument("report_root", type=Path)
    args = parser.parse_args(argv)
    try:
        count = verify_required_tests(args.report_root, REQUIRED[args.suite])
    except ValueError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(f"PASS {args.suite}: {count} required device testcases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
