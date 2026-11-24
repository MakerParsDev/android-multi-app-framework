"""Fail-closed contract for required Android instrumentation evidence."""

import tempfile
import unittest
from pathlib import Path

import assert_device_junit as gate


CLASS = "example.DeviceTest"
REQUIRED = [(CLASS, "actionIsReachable"), (CLASS, "actionRemainsNamed")]


def report(root: Path, *, cases: str, suite_attributes: str = "") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / "TEST-device.xml"
    path.write_text(
        f'<testsuite {suite_attributes}>{cases}</testsuite>', encoding="utf-8"
    )
    return path


def case(method: str, marker: str = "", klass: str = CLASS) -> str:
    return f'<testcase classname="{klass}" name="{method}">{marker}</testcase>'


def passing_cases() -> str:
    return "".join(case(method) for _, method in REQUIRED)


class DeviceJunitTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_accepts_exact_required_passes(self) -> None:
        report(self.root, cases=passing_cases(), suite_attributes='tests="2"')
        self.assertEqual(gate.verify_required_tests(self.root, REQUIRED), 2)

    def test_rejects_nonpassing_required_case(self) -> None:
        for marker in ("<failure/>", "<error/>", "<skipped/>"):
            with self.subTest(marker=marker):
                report(self.root, cases=case(REQUIRED[0][1], marker) + case(REQUIRED[1][1]))
                with self.assertRaises(ValueError):
                    gate.verify_required_tests(self.root, REQUIRED)

    def test_rejects_empty_missing_or_duplicate_cases(self) -> None:
        for cases in ("", case(REQUIRED[0][1]), passing_cases() + case(REQUIRED[0][1])):
            with self.subTest(cases=cases):
                report(self.root, cases=cases)
                with self.assertRaises(ValueError):
                    gate.verify_required_tests(self.root, REQUIRED)

    def test_rejects_no_reports(self) -> None:
        with self.assertRaises(ValueError):
            gate.verify_required_tests(self.root, REQUIRED)

    def test_rejects_malformed_report(self) -> None:
        report(self.root, cases=passing_cases()).write_text("<testsuite>", encoding="utf-8")
        with self.assertRaises(ValueError):
            gate.verify_required_tests(self.root, REQUIRED)

    def test_rejects_other_failure_even_if_required_cases_pass(self) -> None:
        report(self.root, cases=passing_cases() + case("unrelated", "<failure/>"))
        with self.assertRaises(ValueError):
            gate.verify_required_tests(self.root, REQUIRED)

    def test_rejects_suite_failure_without_case(self) -> None:
        report(self.root, cases=passing_cases(), suite_attributes='errors="1"')
        with self.assertRaises(ValueError):
            gate.verify_required_tests(self.root, REQUIRED)

    def test_rejects_non_junit_document(self) -> None:
        report(self.root, cases=passing_cases()).write_text(
            f"<unrelated>{passing_cases()}</unrelated>", encoding="utf-8"
        )
        with self.assertRaises(ValueError):
            gate.verify_required_tests(self.root, REQUIRED)

    def test_reader_suites_require_the_exact_user_journeys(self) -> None:
        expected = {
            "yasin": [
                ("com.parsfilo.contentapp.ui.YasinReaderActionsDeviceTest", "jumpToVerseTwelveAndSavePlaceFromReaderTools"),
            ],
            "vakia": [
                ("com.parsfilo.contentapp.ui.ContentReaderRotationRegressionTest", "lastVerseRemainsReachableAcrossRepeatedOrientationChanges"),
                ("com.parsfilo.contentapp.ui.ContentReaderRotationRegressionTest", "localizedArabicKeyboardDigitsCanJumpToLastVerse"),
            ],
        }
        for suite, required in expected.items():
            with self.subTest(suite=suite):
                self.assertEqual(gate.REQUIRED[suite], required)
                cases = "".join(case(method, klass=klass) for klass, method in required)
                report(self.root, cases=cases)
                self.assertEqual(gate.main([suite, str(self.root)]), 0)
                klass, method = required[0]
                report(self.root, cases=cases.replace(case(method, klass=klass), case(method, "<skipped/>", klass)))
                self.assertNotEqual(gate.main([suite, str(self.root)]), 0)

    def test_cli_rejects_missing_evidence(self) -> None:
        self.assertNotEqual(gate.main(["auth", str(self.root)]), 0)


if __name__ == "__main__":
    unittest.main()
