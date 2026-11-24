"""The hosted device lanes must actually run and retain required test evidence."""

import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def load(name: str) -> dict:
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text())


def step(job: dict, name: str) -> dict:
    return next(item for item in job["steps"] if item.get("name") == name)


def test_manual_connected_tests_use_real_managed_device_and_fail_closed() -> None:
    workflow = load("connected-tests.yml")
    event = workflow.get("on", workflow.get(True))
    assert event == {"workflow_dispatch": None}
    job = workflow["jobs"]["instrumentation-tests"]
    command = step(job, "Run managed-device smoke tests")["run"]
    assert "ciPixel2Api30AmenerrasuluDebugAndroidTest" in command
    assert "-PciSmoke=true" in command
    assert "|| true" not in command
    assert "scripts/ci/setup_managed_device_sdk.sh" in step(job, "Set up pinned Android SDK")["run"]
    assert "/dev/kvm" in step(job, "Enable KVM acceleration")["run"]
    assert "assert_device_junit.py app" in step(job, "Require app JUnit PASS")["run"]
    assert step(job, "Upload test results")["if"] == "always()"


def test_daily_device_smoke_includes_feature_tests_without_another_runner() -> None:
    workflow = load("device-smoke.yml")
    job = workflow["jobs"]["managed-device-smoke"]
    run = step(job, "Run accessibility regression tests")
    assert run["if"] == "${{ !inputs.quran_e2e_only }}"
    for module in ("auth", "otherapps"):
        assert f":feature:{module}:ciPixel2Api30DebugAndroidTest" in run["run"]
        gradle = (ROOT / f"feature/{module}/build.gradle.kts").read_text()
        assert 'create("ciPixel2Api30")' in gradle
        assert 'systemImageSource = "aosp-atd"' in gradle
        assert "apiLevel = 30" in gradle
    assert "|| true" not in run["run"]
    gate = step(job, "Require accessibility JUnit PASS")
    assert gate["if"] == "${{ !inputs.quran_e2e_only }}"
    for module in ("auth", "otherapps"):
        assert f"assert_device_junit.py {module}" in gate["run"]
        assert f"feature/{module}/build/outputs/androidTest-results/managedDevice/" in gate["run"]
        assert f"feature/{module}/build/outputs/androidTest-results/managedDevice/" in step(job, "Upload managed-device reports")["with"]["path"]


class DeviceEvidenceWorkflowTest(unittest.TestCase):
    def test_manual_lane(self) -> None:
        test_manual_connected_tests_use_real_managed_device_and_fail_closed()

    def test_daily_lane(self) -> None:
        test_daily_device_smoke_includes_feature_tests_without_another_runner()


if __name__ == "__main__":
    unittest.main()
