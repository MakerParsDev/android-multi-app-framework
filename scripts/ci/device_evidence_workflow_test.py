"""The hosted device lanes must actually run and retain required test evidence."""

import os
import subprocess
import tempfile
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
    assert set(event) == {"workflow_dispatch"}
    suite_input = event["workflow_dispatch"]["inputs"]["suite"]
    assert suite_input["type"] == "choice"
    assert suite_input["default"] == "app"
    assert suite_input["options"] == ["app", "yasin", "vakia"]
    job = workflow["jobs"]["instrumentation-tests"]
    runner = step(job, "Run managed-device smoke tests")
    assert runner["env"] == {
        "GRADLE_TASK": "${{ steps.suite.outputs.task }}",
        "TEST_FILTER": "${{ steps.suite.outputs.test_filter }}",
    }
    command = runner["run"]
    assert './gradlew "$GRADLE_TASK"' in command
    assert '"$TEST_FILTER"' in command
    assert workflow["concurrency"]["group"] == "connected-tests-${{ inputs.suite }}"
    for name in ("Generate CI-only Firebase placeholder", "Clean CI-only Firebase placeholder"):
        config_step = step(job, name)
        assert config_step["env"]["FLAVOR"] == "${{ steps.suite.outputs.flavor }}"
        assert '--flavors "$FLAVOR"' in config_step["run"]
    assert step(job, "Clean CI-only Firebase placeholder")["if"] == "${{ always() && steps.suite.outcome == 'success' }}"
    assert "-PciSmoke=true" in command
    assert "|| true" not in command
    assert "scripts/ci/setup_managed_device_sdk.sh" in step(job, "Set up pinned Android SDK")["run"]
    assert "/dev/kvm" in step(job, "Enable KVM acceleration")["run"]
    gate = step(job, "Require app JUnit PASS")
    assert gate["env"] == {
        "DEVICE_SUITE": "${{ steps.suite.outputs.suite }}",
        "FLAVOR": "${{ steps.suite.outputs.flavor }}",
    }
    assert 'assert_device_junit.py "$DEVICE_SUITE"' in gate["run"]
    assert 'managedDevice/debug/flavors/$FLAVOR/' in gate["run"]
    assert step(job, "Upload test results")["if"] == "always()"
    assert step(job, "Upload test results")["with"]["if-no-files-found"] == "error"


def test_reader_suite_selection_is_bounded_and_fail_closed() -> None:
    job = load("connected-tests.yml")["jobs"]["instrumentation-tests"]
    select = step(job, "Select device suite")
    assert select["env"]["DEVICE_SUITE"] == "${{ inputs.suite }}"
    expected = {
        "app": ("amenerrasulu", "ciPixel2Api30AmenerrasuluDebugAndroidTest", "notClass=com.parsfilo.contentapp.quran.QuranLastReadInstalledAppE2ETest"),
        "yasin": ("yasinsuresi", "ciPixel2Api30YasinsuresiDebugAndroidTest", "class=com.parsfilo.contentapp.ui.YasinReaderActionsDeviceTest"),
        "vakia": ("vakiasuresi", "ciPixel2Api30VakiasuresiDebugAndroidTest", "class=com.parsfilo.contentapp.ui.ContentReaderRotationRegressionTest"),
    }
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "outputs"
        for suite, (flavor, task, test_filter) in expected.items():
            output.write_text("")
            result = subprocess.run(
                ["bash", "-c", select["run"]],
                env={**os.environ, "DEVICE_SUITE": suite, "GITHUB_OUTPUT": str(output)},
                capture_output=True,
                text=True,
                check=True,
            )
            assert result.returncode == 0
            assert dict(line.split("=", 1) for line in output.read_text().splitlines()) == {
                "suite": suite, "flavor": flavor, "task": task,
                "test_filter": "-Pandroid.testInstrumentationRunnerArguments." + test_filter,
            }
        output.write_text("")
        result = subprocess.run(
            ["bash", "-c", select["run"]],
            env={**os.environ, "DEVICE_SUITE": "unknown", "GITHUB_OUTPUT": str(output)},
            capture_output=True,
            text=True,
        )
        assert result.returncode != 0
        assert output.read_text() == ""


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

    def test_suite_selection(self) -> None:
        test_reader_suite_selection_is_bounded_and_fail_closed()

    def test_daily_lane(self) -> None:
        test_daily_device_smoke_includes_feature_tests_without_another_runner()


if __name__ == "__main__":
    unittest.main()
