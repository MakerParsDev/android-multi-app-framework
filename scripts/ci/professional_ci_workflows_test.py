#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PINS = json.loads((ROOT / "config/pinned-github-actions.json").read_text(encoding="utf-8"))
UPLOAD_SHA = PINS["actions/upload-artifact"]["sha"]
DEPENDENCY_REVIEW_SHA = PINS["actions/dependency-review-action"]["sha"]
GRADLE_ACTIONS_SHA = PINS["gradle/actions"]["sha"]
CODEQL_SHA = PINS["github/codeql-action"]["sha"]
ATTEST_SHA = PINS["actions/attest"]["sha"]
SETUP_NODE_SHA = PINS["actions/setup-node"]["sha"]
SETUP_PYTHON_SHA = PINS["actions/setup-python"]["sha"]


def load(path: str) -> dict:
    value = yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return value


def named_step(job: dict, name: str) -> dict:
    return next(step for step in job["steps"] if step.get("name") == name)


def source_block(source: str, marker: str, start: int = 0) -> str:
    marker_index = source.index(marker, start)
    block_start = source.index("{", marker_index)
    depth = 0
    for index in range(block_start, len(source)):
        character = source[index]
        if character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0:
                return source[block_start : index + 1]
    raise AssertionError(f"unterminated source block: {marker}")


def test_ci_gate_has_required_jobs() -> None:
    workflow = load(".github/workflows/ci-pr.yml")
    jobs = workflow["jobs"]
    for name in (
        "security-gate",
        "analyze-impact",
        "side-projects",
        "static-analysis",
        "validate-and-test",
        "kover-coverage",
        "aggregate-gate",
    ):
        assert name in jobs, f"missing job: {name}"


def test_ci_security_gate_uses_full_history_checkout() -> None:
    workflow = load(".github/workflows/ci-pr.yml")
    security = workflow["jobs"]["security-gate"]
    for step in security["steps"]:
        if step.get("uses", "").startswith("actions/checkout@"):
            assert step["with"]["persist-credentials"] is False
            assert step["with"]["fetch-depth"] == 0
            break


def test_ci_quality_jobs_depend_on_impact_analysis() -> None:
    jobs = load(".github/workflows/ci-pr.yml")["jobs"]
    for job_name in ("static-analysis", "validate-and-test", "android-lint"):
        needs = jobs[job_name]["needs"]
        if isinstance(needs, str):
            needs = [needs]
        assert "analyze-impact" in needs


def test_side_project_changes_are_a_hard_pr_gate() -> None:
    workflow = load(".github/workflows/ci-pr.yml")
    jobs = workflow["jobs"]
    analyze = jobs["analyze-impact"]
    assert "has_side_project_changes" in analyze["outputs"]

    side_projects = jobs["side-projects"]
    assert side_projects["needs"] == "analyze-impact"
    assert (
        side_projects["if"]
        == "needs.analyze-impact.outputs.has_side_project_changes == 'true'"
    )
    assert "continue-on-error" not in side_projects

    aggregate = jobs["aggregate-gate"]
    assert "side-projects" in aggregate["needs"]
    check_step = named_step(aggregate, "Check required jobs")
    assert (
        check_step["env"]["SIDE_PROJECT_RESULT"]
        == "${{ needs.side-projects.result }}"
    )
    assert 'check_result "$SIDE_PROJECT_RESULT" "$HAS_SIDE_PROJECT_CHANGES"' in check_step["run"]


def test_ci_enforces_and_uploads_kover_reports() -> None:
    quality = load(".github/workflows/ci-pr.yml")["jobs"]["kover-coverage"]
    steps = quality["steps"]
    run_commands = "\n".join(step.get("run", "") for step in steps)
    for task in (
        "koverVerifyQuality",
        "koverXmlReportQuality",
        "koverHtmlReportQuality",
        "validate_critical_coverage",
    ):
        assert task in run_commands
    upload = named_step(quality, "Upload coverage reports")
    assert upload["if"] == "always()"
    assert upload["uses"] == f"actions/upload-artifact@{UPLOAD_SHA}"
    assert upload["with"]["retention-days"] == 14


def test_ci_generates_secret_free_firebase_configs_for_tests() -> None:
    workflow_path = ROOT / ".github/workflows/ci-pr.yml"
    raw = workflow_path.read_text(encoding="utf-8")
    quality = load(".github/workflows/ci-pr.yml")["jobs"]["validate-and-test"]
    steps = quality["steps"]
    names = [step.get("name") for step in steps]
    assert "FIREBASE_CONFIGS_ZIP_BASE64" not in raw
    assert "materialize_firebase_configs.py" not in raw
    assert "Generate secret-free Firebase placeholders" in names
    generate = named_step(quality, "Generate secret-free Firebase placeholders")
    cleanup = named_step(quality, "Clean secret-free Firebase placeholders")
    assert "generate_ci_google_services.py --flavors all" in generate["run"]
    assert cleanup["if"] == "always()"
    assert "generate_ci_google_services.py --clean --flavors all" in cleanup["run"]
    assert names.index("Generate secret-free Firebase placeholders") < names.index(
        "Run version validation and unit tests"
    )


def test_security_runs_dependency_review_only_for_pull_requests() -> None:
    jobs = load(".github/workflows/security.yml")["jobs"]
    review = jobs["dependency-review"]
    assert review["if"] == "github.event_name == 'pull_request'"
    assert review["permissions"] == {"contents": "read"}
    uses = [
        step["uses"]
        for step in review["steps"]
        if step.get("uses", "").startswith("actions/dependency-review")
    ]
    assert uses == [f"actions/dependency-review-action@{DEPENDENCY_REVIEW_SHA}"]


def test_dependency_submission_is_trusted_and_job_scoped() -> None:
    workflow = load(".github/workflows/dependency-submission.yml")
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["submit-gradle-dependencies"]
    assert job["permissions"] == {"contents": "write"}
    step = named_step(job, "Submit Gradle dependency graph")
    assert step["uses"] == f"gradle/actions/dependency-submission@{GRADLE_ACTIONS_SHA}"
    assert step["with"]["dependency-graph"] == "generate-and-submit"
    assert step["with"]["cache-read-only"] is True


def test_codeql_uses_manual_kotlin_build_and_cleans_placeholder() -> None:
    workflow = load(".github/workflows/codeql.yml")
    job = workflow["jobs"]["analyze-java-kotlin"]
    assert job["permissions"] == {"contents": "read", "security-events": "write"}
    assert "if" not in job, "CodeQL required check must also run for Dependabot PRs"
    fallback = named_step(job, "Resolve verified CodeQL bundle fallback")
    assert fallback["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert "curl --fail --silent --show-error --location --head" in fallback["run"]
    assert "repos/github/codeql-action/releases/assets/692239162" in fallback["run"]
    assert "dbeb8e2f4454bf4aad35fe16d8770dcc4a4ce0c3585d8952d57e41905396aff8" in fallback["run"]
    assert "sha256sum --check --status" in fallback["run"]
    assert 'echo "tools=$bundle" >> "$GITHUB_OUTPUT"' in fallback["run"]
    init = named_step(job, "Initialize CodeQL")
    assert init["uses"] == f"github/codeql-action/init@{CODEQL_SHA}"
    assert init["with"] == {
        "languages": "java-kotlin",
        "build-mode": "manual",
        "queries": "security-extended",
        "tools": "${{ steps.codeql-bundle.outputs.tools }}",
    }
    build = named_step(job, "Build representative flavor for CodeQL")
    assert "assembleKuran_kerimDebug" in build["run"]
    cleanup = named_step(job, "Remove CI-only Firebase placeholder")
    assert cleanup["if"] == "always()"
    analyze = named_step(job, "Analyze Java and Kotlin")
    assert analyze["uses"] == f"github/codeql-action/analyze@{CODEQL_SHA}"


def test_physical_performance_is_manual_and_serial() -> None:
    workflow = load(".github/workflows/physical-performance.yml")
    event = workflow.get("on", workflow.get(True))
    assert set(event) == {"workflow_dispatch"}
    job = workflow["jobs"]["benchmark"]
    assert job["runs-on"] == ["self-hosted", "android-performance"]
    assert "strategy" not in job
    assert job["permissions"] == {"contents": "read"}
    assert "environment" not in job
    runs = "\n".join(step.get("run", "") for step in job["steps"])
    assert "run_physical_performance.sh" in runs
    assert "ro.kernel.qemu" in runs
    assert "emulator-*" in runs
    assert "DOPPLER_TOKEN" not in str(job)
    script = (ROOT / "scripts/ci/run_physical_performance.sh").read_text(
        encoding="utf-8"
    )
    assert "trap cleanup EXIT" in script
    assert "exactly one authorized Android device" in script
    assert "benchmarkIterations" in script
    assert "window_animation_scale" in script
    assert "transition_animation_scale" in script
    assert "animator_duration_scale" in script
    assert 'cd "$repo_root"' in script
    assert "--max-workers=1" in script
    actionlint = load(".github/actionlint.yaml")
    assert "android-performance" in actionlint["self-hosted-runner"]["labels"]


def test_baseline_profiles_workflow_is_full_speed_and_safe() -> None:
    workflow = load(".github/workflows/baseline-profiles.yml")
    event = workflow.get("on", workflow.get(True))
    assert "schedule" in event
    assert "workflow_dispatch" in event
    assert workflow["permissions"] == {"contents": "read"}
    matrix_job = workflow["jobs"]["generate"]
    assert "max-parallel" not in matrix_job["strategy"]
    assert matrix_job["strategy"]["fail-fast"] is False
    assert matrix_job["permissions"] == {"contents": "read"}
    assert matrix_job["needs"] == ["resolve"]
    aggregate = workflow["jobs"]["aggregate"]
    assert aggregate["permissions"] == {"contents": "read"}
    assert aggregate["needs"] == ["resolve", "generate"]
    assert "vars.PERFORMANCE_AUTOMATION_ENABLED == 'true'" in aggregate["if"]
    runs = "\n".join(step.get("run", "") for step in matrix_job["steps"])
    assert "performance_profile_policy.py task" in runs
    assert "performance_profile_policy.py normalize-source" in runs
    assert "generate_ci_google_services.py --clean" in runs
    assert "swiftshader_indirect" in runs
    assert "setup-performance-device-sdk.sh" in runs

    fixture = named_step(matrix_job, "Generate benchmark-only offline audio fixture")["run"]
    assert "app/src/nonMinifiedRelease/assets/audio.mp3" in fixture
    assert "anullsrc=" in fixture
    assert "libmp3lame" in fixture
    assert "ffmpeg -nostdin -v error -i" in fixture
    assert "app/src/main/assets" not in fixture


def test_managed_device_is_pinned_and_scheduled() -> None:
    workflow = load(".github/workflows/device-smoke.yml")
    event = workflow.get("on", workflow.get(True))
    assert event["schedule"] == [{"cron": "41 2 * * *"}]
    assert "workflow_dispatch" in event
    manual_input = event["workflow_dispatch"]["inputs"]["quran_e2e_only"]
    assert manual_input["type"] == "boolean"
    assert manual_input["default"] is False
    assert manual_input["required"] is False
    # Dedicated and shared runs must not cancel each other.
    assert "dedicated-quran-e2e" in workflow["concurrency"]["group"]

    gradle = (ROOT / "app/build.gradle.kts").read_text(encoding="utf-8")
    for value in (
        'create("ciPixel2Api30")',
        'device = "Pixel 2"',
        "apiLevel = 30",
        'systemImageSource = "aosp-atd"',
        'testedAbi = "x86_64"',
    ):
        assert value in gradle
    job = workflow["jobs"]["managed-device-smoke"]
    kvm = named_step(job, "Enable KVM acceleration")["run"]
    assert "[[ ! -e /dev/kvm ]]" in kvm
    assert "::error::GitHub runner does not expose /dev/kvm" in kvm
    assert "exit 1" in kvm
    assert "sudo chmod 0666 /dev/kvm" in kvm
    assert "stat --format='%A %a %U:%G %n' /dev/kvm" in kvm
    assert "udevadm trigger" not in kvm
    assert "test -r /dev/kvm" in kvm
    assert "test -w /dev/kvm" in kvm
    command = named_step(job, "Run managed-device smoke tests")["run"]
    assert "ciPixel2Api30Kuran_kerimDebugAndroidTest" in command
    assert "-PciSmoke=true" in command
    assert "swiftshader_indirect" in command
    assert "--no-configuration-cache" in command
    # Shared daily smoke excludes destructive Quran fixtures; explicit manual
    # dispatch runs that test alone on an isolated fresh managed device.
    assert "QURAN_E2E_ONLY" in command
    assert "android.testInstrumentationRunnerArguments.notClass=com.parsfilo.contentapp.quran.QuranLastReadInstalledAppE2ETest" in command
    assert "android.testInstrumentationRunnerArguments.class=com.parsfilo.contentapp.quran.QuranLastReadInstalledAppE2ETest" in command
    assert 'if [[ "$QURAN_E2E_ONLY" == "true" ]]' in command
    assert '"$test_filter"' in command
    dependency_policy = load("config/dependency-policy.json")
    allowlist = {
        entry["coordinate"]
        for entry in dependency_policy["transitive_prerelease_allowlist"]
    }
    assert "com.google.testing.platform:*" in allowlist
    audio_gate = named_step(job, "Require retained audio navigation JUnit PASS")
    assert audio_gate["if"] == "${{ !inputs.quran_e2e_only }}"
    assert "scripts/ci/assert_audio_nav_junit.py" in audio_gate["run"]
    assert "app/build/outputs/androidTest-results/managedDevice/" in audio_gate["run"]
    upload = named_step(job, "Upload managed-device reports")
    assert upload["with"]["retention-days"] == 14
    assert upload["if"] == "always()"


def test_ci_smoke_build_disables_remote_firebase_startup() -> None:
    gradle = (ROOT / "app/build.gradle.kts").read_text(encoding="utf-8")
    assert 'buildConfigField("boolean", "CI_SMOKE", "false")' in gradle
    assert 'gradleProperty("ciSmoke")' in gradle
    assert 'buildConfigField("boolean", "CI_SMOKE", smoke.toString())' in gradle

    manifest = (ROOT / "app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    disabled_metadata = (
        "firebase_performance_collection_deactivated",
        "firebase_analytics_collection_deactivated",
    )
    enabled_metadata = (
        "firebase_crashlytics_collection_enabled",
        "firebase_messaging_auto_init_enabled",
        "firebase_data_collection_default_enabled",
    )
    for key in disabled_metadata:
        assert (
            f'android:name="{key}"\n            android:value="${{ciSmokeFirebaseDisabled}}"'
            in manifest
        )
    for key in enabled_metadata:
        assert (
            f'android:name="{key}"\n            android:value="${{ciSmokeFirebaseEnabled}}"'
            in manifest
        )

    app = (ROOT / "app/src/main/java/com/parsfilo/contentapp/App.kt").read_text(
        encoding="utf-8"
    )
    guard_index = app.index("if (BuildConfig.CI_SMOKE)")
    guard_block_end = app.index("        }", guard_index)
    guard_block = app[guard_index:guard_block_end]
    assert "CI smoke startup complete" in guard_block
    assert "return" in guard_block
    first_remote_initialization = min(
        app.index("appAnalytics.setAnalyticsCollectionEnabled"),
        app.index("FirebaseCrashlytics.getInstance"),
        app.index("runtimeObservability.configure"),
        app.index("appCheckInstaller.install"),
    )
    assert guard_index < first_remote_initialization
    assert (
        app.index("return", guard_index, guard_block_end) < first_remote_initialization
    )

    for path in (
        ROOT / "app/src/androidTest/java/com/parsfilo/contentapp/AppLaunchSmokeTest.kt",
        ROOT
        / "app/src/androidTest/java/com/parsfilo/contentapp/SimpleInteractionSmokeTest.kt",
    ):
        assert (
            "androidx.compose.ui.test.junit4.v2.createAndroidComposeRule"
            in path.read_text(encoding="utf-8")
        )


def test_performance_startup_skips_prompts_and_remote_services() -> None:
    activity = (
        ROOT / "app/src/main/java/com/parsfilo/contentapp/MainActivity.kt"
    ).read_text(encoding="utf-8")
    runtime_start = activity.index("private fun startRuntimeServices()")
    runtime_end = activity.index("\n    override fun onNewIntent", runtime_start)
    runtime_block = activity[runtime_start:runtime_end]
    guard_index = runtime_block.index("if (BuildConfig.CI_SMOKE)")
    return_index = runtime_block.index("return", guard_index)
    for remote_call in (
        "observePermissionPrompts()",
        ".pushRegistrationReasons()",
        "pushRegistrationManager.syncRegistration(reason)",
        "adOrchestrator.initialize(this, lifecycleScope)",
    ):
        assert return_index < runtime_block.index(remote_call)
    assert 'pushRegistrationManager.syncRegistration("app_start")' not in runtime_block

    content_app = (
        ROOT / "app/src/main/java/com/parsfilo/contentapp/ui/ContentApp.kt"
    ).read_text(encoding="utf-8")
    update_effect = content_app.index("LaunchedEffect(Unit)")
    update_guard = source_block(
        content_app, "if (!BuildConfig.CI_SMOKE)", update_effect
    )
    assert "updateGateViewModel.checkForUpdate()" in update_guard

    route_effect = content_app.index("LaunchedEffect(selectedTopLevelRoute)")
    route_guard = source_block(content_app, "if (!BuildConfig.CI_SMOKE)", route_effect)
    assert "appAnalytics.logTabSelected" in route_guard

    view_model = (
        ROOT / "app/src/main/java/com/parsfilo/contentapp/ui/MainViewModel.kt"
    ).read_text(encoding="utf-8")
    init_start = view_model.index("        init {")
    refresh_guard = source_block(view_model, "if (!BuildConfig.CI_SMOKE)", init_start)
    assert "otherAppsRepository.refreshIfNeeded()" in refresh_guard


def test_release_is_manual_protected_and_attested() -> None:
    workflow = load(".github/workflows/release-attested.yml")
    event = workflow.get("on", workflow.get(True))
    assert list(event) == ["workflow_dispatch"]
    job = workflow["jobs"]["build-attest-release"]
    assert job["environment"] == "play-internal"
    assert job["permissions"] == {
        "contents": "read",
        "id-token": "write",
        "attestations": "write",
    }
    assert "DOPPLER_TOKEN" not in job.get("env", {})
    validate = named_step(job, "Validate Doppler bootstrap")
    assert validate["env"]["DOPPLER_TOKEN"] == "${{ secrets.DOPPLER_TOKEN }}"
    build = named_step(job, "Build signed AAB with Doppler")
    assert build["env"]["DOPPLER_TOKEN"] == "${{ secrets.DOPPLER_TOKEN }}"
    assert "scripts/doppler-run.sh" in build["run"]
    assert "scripts/ci/build_attested_release.sh" in build["run"]
    node = named_step(job, "Set up Node 24")
    assert node["uses"] == f"actions/setup-node@{SETUP_NODE_SHA}"
    assert node["with"]["node-version"] == "24.18.0"
    assert (
        node["with"]["cache-dependency-path"]
        == "side-projects/cloudflare/workers/content-api/package-lock.json"
    )
    release_script = (ROOT / "scripts/ci/build_attested_release.sh").read_text(
        encoding="utf-8"
    )
    assert "restore_firebase_configs.sh" in release_script
    assert "verify_google_signin_config.py" in release_script
    assert "performance_profile_policy.py validate-source" in release_script
    assert (
        "validate${RELEASE_CAPITALIZED}ReleaseBaselineProfileInBundle" in release_script
    )
    assert "--no-configuration-cache" in release_script
    assert "bundle${RELEASE_CAPITALIZED}Release" not in release_script
    assert "publish" not in release_script.lower()
    attest = named_step(job, "Attest signed AAB")
    assert attest["uses"] == f"actions/attest@{ATTEST_SHA}"
    prepare = named_step(job, "Prepare AAB and checksum")["run"]
    assert 'artifact_name="$(basename "$artifact")"' in prepare
    assert (
        '(cd dist && sha256sum "$artifact_name" > "${artifact_name}.sha256")' in prepare
    )
    assert 'sha256sum "$artifact" > "${artifact}.sha256"' not in prepare
    upload = named_step(job, "Upload signed AAB and checksum")
    assert upload["with"]["if-no-files-found"] == "error"


def test_ci_aggregate_gate_enforces_all_required_jobs() -> None:
    job = load(".github/workflows/ci-pr.yml")["jobs"]["aggregate-gate"]
    assert job["if"] == "always()"
    assert set(job["needs"]) >= {
        "security-gate",
        "static-analysis",
        "validate-and-test",
        "kover-coverage",
    }
    command = named_step(job, "Check required jobs")["run"]
    assert "SECURITY_GATE_RESULT" in command
    assert "ANALYZE_IMPACT_RESULT" in command
    assert 'check_result "$STATIC_ANALYSIS_RESULT" "$HAS_CODE"' in command
    assert 'check_result "$VALIDATE_TEST_RESULT" "$HAS_CODE"' in command
    assert 'check_result "$KOVER_COVERAGE_RESULT" "$HAS_CODE"' in command


def test_deprecated_internal_track_workflow_is_removed() -> None:
    assert not (ROOT / ".github/workflows/deploy-internal-track.yml").exists()
    assert not (ROOT / ".github/workflows.disabled/deploy-internal-track.yml").exists()


def test_play_internal_builds_attests_and_publishes_one_exact_aab() -> None:
    workflow = load(".github/workflows/play-internal.yml")
    event = workflow.get("on", workflow.get(True))
    assert list(event) == ["workflow_dispatch"]
    job = workflow["jobs"]["publish-internal"]
    assert job["environment"] == "play-internal"
    assert job["permissions"] == {
        "contents": "read",
        "id-token": "write",
        "attestations": "write",
    }
    node = named_step(job, "Set up Node 24")
    assert node["uses"] == f"actions/setup-node@{SETUP_NODE_SHA}"
    assert node["with"]["node-version"] == "24.18.0"
    dependencies = named_step(job, "Install pinned Play publisher dependencies")
    assert "--require-hashes" in dependencies["run"]
    assert "requirements-play-publisher.txt" in dependencies["run"]
    build = named_step(job, "Build one signed AAB with next Play version code")
    assert "scripts/doppler-run.sh" in build["run"]
    assert "build_play_internal_release.sh" in build["run"]
    play_script = (ROOT / "scripts/ci/build_play_internal_release.sh").read_text(
        encoding="utf-8"
    )
    assert "restore_firebase_configs.sh" in play_script
    assert "performance_profile_policy.py validate-source" in play_script
    assert "validate${RELEASE_CAPITALIZED}ReleaseBaselineProfileInBundle" in play_script
    assert "--no-configuration-cache" in play_script
    assert "bundle${RELEASE_CAPITALIZED}Release" not in play_script
    attest = named_step(job, "Attest exact signed AAB")
    assert attest["uses"] == f"actions/attest@{ATTEST_SHA}"
    publish = named_step(job, "Publish exact attested AAB to Play internal")
    assert "publish_play_internal.py" in publish["run"]
    assert "--track internal" in publish["run"]
    assert publish["env"]["AAB_PATH"] == "${{ steps.artifact.outputs.subject_path }}"
    assert publish["env"]["DOPPLER_TOKEN"] == "${{ secrets.DOPPLER_TOKEN }}"
    prepare = named_step(job, "Prepare exact AAB and checksum")["run"]
    assert 'artifact_name="$(basename "$artifact")"' in prepare
    assert (
        '(cd dist && sha256sum "$artifact_name" > "${artifact_name}.sha256")' in prepare
    )
    assert 'sha256sum "$artifact" > "${artifact}.sha256"' not in prepare
    upload = named_step(job, "Archive signed AAB and checksum before Play")
    assert upload["uses"] == f"actions/upload-artifact@{UPLOAD_SHA}"
    assert upload["with"]["if-no-files-found"] == "error"


def test_play_internal_archives_signed_bundle_before_irreversible_publish() -> None:
    workflow = load(".github/workflows/play-internal.yml")
    steps = workflow["jobs"]["publish-internal"]["steps"]
    names = [step.get("name") for step in steps]
    attested = names.index("Attest exact signed AAB")
    archived = names.index("Archive signed AAB and checksum before Play")
    published = names.index("Publish exact attested AAB to Play internal")
    assert attested < archived < published

    archive = named_step({"steps": steps}, "Archive signed AAB and checksum before Play")
    assert archive["uses"] == f"actions/upload-artifact@{UPLOAD_SHA}"
    assert archive["with"]["if-no-files-found"] == "error"
    assert "steps.release-inputs.outputs.retention_days" in str(archive["with"]["retention-days"])
    assert "steps.artifact.outputs.subject_path" in archive["with"]["path"]
    assert "steps.artifact.outputs.subject_path }}.sha256" in archive["with"]["path"]
    assert "dist/play-internal-publication.json" not in archive["with"]["path"]
    assert "continue-on-error" not in archive
    assert "github.run_attempt" in archive["with"]["name"]
    assert archive.get("if", "success()") != "always()"

    publish = steps[published]
    assert "GITHUB_STEP_SUMMARY" in publish["run"]
    assert "play-internal-publication.json" in publish["run"]
    assert not any("actions/upload-artifact@" in step.get("uses", "") for step in steps[published + 1 :])

def test_play_internal_summary_uses_published_report_without_new_upload() -> None:
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        workflow = load(".github/workflows/play-internal.yml")
        publish = named_step(workflow["jobs"]["publish-internal"], "Publish exact attested AAB to Play internal")
        summary_code = publish["run"].split("python3 - <<'PY_SUMMARY'\n", 1)[1].split(
            "\nPY_SUMMARY", 1
        )[0]
        report = {
            "packageName": "com.example.yasin",
            "versionCode": 93,
            "track": "internal",
            "releaseName": "internal-test",
            "sha256": "a" * 64,
        }
        dist = tmp_path / "dist"
        dist.mkdir()
        (dist / "play-internal-publication.json").write_text(json.dumps(report), encoding="utf-8")
        summary = tmp_path / "summary.md"
        archive_url = "https://github.com/example/repo/actions/runs/42/artifacts/99"
        result = subprocess.run(
            [sys.executable, "-c", summary_code],
            cwd=tmp_path,
            env={
                **os.environ,
                "GITHUB_STEP_SUMMARY": str(summary),
                "SIGNED_ARCHIVE_URL": archive_url,
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        markdown = summary.read_text(encoding="utf-8")
        assert "Version code: 93" in markdown
        assert "com.example.yasin" in markdown
        assert archive_url in markdown
        assert "a" * 64 in markdown


def test_workflow_audit_executes_regression_contracts() -> None:
    workflow = load(".github/workflows/security.yml")
    steps = workflow["jobs"]["workflow-audit"]["steps"]
    step = named_step({"steps": steps}, "Test PR impact and release safety contracts")
    command = step["run"]
    for filename in (
        "compute_pr_impact_test.py",
        "validate_legacy_release_request_test.py",
        "verify_play_generated_apk_test.py",
        "verify_play_android_oauth_test.py",
        "promote_play_workflow_test.py",
        "professional_ci_workflows_test.py",
        "ci_load_policy_test.py",
        "side_project_quality_contract_test.py",
    ):
        assert filename in command, filename




def test_doppler_official_fallback_verifies_archive_before_install() -> None:
    """Pinned secondary source must fail closed before extracting executable code."""
    installer = (ROOT / "scripts/ci/install_doppler_cli.sh").read_text(encoding="utf-8")
    assert "version='3.76.1'" in installer
    assert "https://packages.doppler.com/public/cli/deb/debian/" in installer
    assert (
        "deb_sha256='7dea74c3126c1b7f5d5dd69464a5a39aa33175f00872b5d0070c2398f22d15fa'"
        in installer
    )
    primary = installer.index('if curl -fsSL')
    fallback = installer.index('echo \'Doppler GitHub release unavailable;')
    verify = installer.index('printf \'%s  %s\\n\' "$deb_sha256"')
    extract = installer.index('dpkg-deb -x "$tmp/$deb_asset"')
    install = installer.index('install -m 0755 "$binary"')
    assert primary < fallback < verify < extract < install
    assert 'binary="$tmp/deb-root/usr/bin/doppler"' in installer
    assert 'printf \'DOPPLER_BIN=%q\\n\'' in installer


def test_legacy_release_bootstrap_is_pinned_and_hash_verified() -> None:
    release = load(".github/workflows/release.yml")
    build = release["jobs"]["build-release"]
    publish = release["jobs"]["publish-play"]

    install = named_step(build, "Install verified Doppler CLI")["run"]
    assert "scripts/ci/install_doppler_cli.sh" in install
    assert "sudo apt-get" not in install and "curl " not in install
    for job, title in (
        (build, "Auto-bump Play version codes"),
        (publish, "Verify Play Console access"),
    ):
        step = named_step(job, title)["run"]
        assert "--require-hashes" in step
        assert "scripts/ci/requirements-play-publisher.txt" in step
        assert "pip install --quiet" not in step

    assert "scripts/ci/install_doppler_cli.sh" in named_step(
        release["jobs"]["security-gate"], "Install verified Doppler CLI"
    )["run"]


def test_play_publisher_lock_matches_direct_requirement_pins() -> None:
    requirements = (
        ROOT / "scripts/ci/requirements-play-publisher.in"
    ).read_text(encoding="utf-8")
    lock = (
        ROOT / "scripts/ci/requirements-play-publisher.txt"
    ).read_text(encoding="utf-8")
    direct_pins = [
        line.strip()
        for line in requirements.splitlines()
        if "==" in line and not line.lstrip().startswith("#")
    ]
    assert direct_pins, "Play publisher must have direct package pins"
    for pin in direct_pins:
        assert any(line.startswith(pin + " ") for line in lock.splitlines()), (
            f"Play publisher lock is stale: {pin}"
        )


def test_play_publisher_lock_respects_minimum_versions() -> None:
    directory = ROOT / "scripts/ci"
    requirements = (directory / "requirements-play-publisher.in").read_text(encoding="utf-8")
    lock = (directory / "requirements-play-publisher.txt").read_text(encoding="utf-8")
    versions = dict(re.findall(r"^([A-Za-z0-9_.-]+)==([^\s;]+)", lock, re.M))

    def numeric_version(value: str) -> tuple[int, ...]:
        assert re.fullmatch(r"\d+(?:\.\d+)*", value), f"Unexpected version: {value}"
        parts = tuple(map(int, value.split(".")))
        return parts + (0,) * max(0, 8 - len(parts))

    floors = re.findall(r"^([A-Za-z0-9_.-]+)>=(\S+)$", requirements, re.M)
    floor_by_name = dict(floors)
    for name, minimum in {"cryptography": "50.0.0", "pyasn1": "0.6.5", "urllib3": "2.8.0"}.items():
        assert name in floor_by_name, f"Missing security floor: {name}"
        assert numeric_version(floor_by_name[name]) >= numeric_version(minimum)
    for name, floor in floors:
        assert name in versions, f"Missing publisher dependency: {name}"
        assert numeric_version(versions[name]) >= numeric_version(floor), (
            f"Publisher lock below minimum: {name}>={floor}"
        )


def test_play_publisher_lock_uses_dependabot_layout_and_hashes() -> None:
    directory = ROOT / "scripts/ci"
    source = directory / "requirements-play-publisher.in"
    compiled = directory / "requirements-play-publisher.txt"
    assert source.is_file() and compiled.is_file()
    assert not (directory / "requirements-play-publisher.lock").exists()
    lock = compiled.read_text(encoding="utf-8")
    assert "pip-compile" in lock and "--generate-hashes" in lock
    assert source.name in lock and compiled.name in lock
    entries = []
    for line in lock.splitlines():
        stripped = line.strip().removesuffix(chr(92)).rstrip()
        if not stripped or stripped.startswith("#"):
            continue
        if re.fullmatch(r"[A-Za-z0-9_.-]+==[^\s;]+", stripped):
            entries.append([stripped, 0])
        else:
            assert entries and re.fullmatch(
                r"--hash=sha256:[0-9a-f]{64}", stripped
            ), f"Unexpected unhashed publisher requirement: {stripped}"
            entries[-1][1] += 1
    assert entries and all(count > 0 for _, count in entries)


def test_ad_inspector_is_opt_in_and_limited_to_issue_337_internal_builds() -> None:
    workflow = load(".github/workflows/play-internal.yml")
    event = workflow.get("on", workflow.get(True))
    inputs = event["workflow_dispatch"]["inputs"]
    inspector_input = inputs["enable_ad_inspector_debug"]
    assert inspector_input["type"] == "boolean"
    assert inspector_input["default"] is False

    job = workflow["jobs"]["publish-internal"]
    validate = named_step(job, "Validate release inputs")
    assert "REQUESTED_AD_INSPECTOR_DEBUG" in job["env"]
    assert "--enable-ad-inspector-debug" in validate["run"]
    build = named_step(job, "Build one signed AAB with next Play version code")
    assert "steps.release-inputs.outputs.enable_ad_inspector_debug" in build["env"]["ENABLE_AD_INSPECTOR_DEBUG"]
    publish = named_step(job, "Publish exact attested AAB to Play internal")
    assert publish["env"]["RELEASE_NAME"] == "${{ steps.release-inputs.outputs.release_name_prefix }}"
    assert 'RELEASE_NAME="${RELEASE_NAME}-${GITHUB_SHA:0:12}"' in publish["run"]
    assert "[[ ${#RELEASE_NAME} -le 50 ]]" in publish["run"]
    assert len("internal-ad-inspector-debug-" + "a" * 12) <= 50
    assert "steps.release-inputs.outputs.enable_ad_inspector_debug" in publish["env"]["ENABLE_AD_INSPECTOR_DEBUG"]

    release_script = (ROOT / "scripts/ci/build_play_internal_release.sh").read_text(
        encoding="utf-8"
    )
    assert "ENABLE_AD_INSPECTOR_DEBUG" in release_script
    assert "-PenableAdInspectorDebug=true" in release_script
    assert "namazsurelerivedualarsesli|ismiazamduasi" in release_script

    gradle = (ROOT / "app/build.gradle.kts").read_text(encoding="utf-8")
    assert 'gradleProperty("enableAdInspectorDebug")' in gradle
    assert 'buildConfigField("boolean", "ENABLE_AD_INSPECTOR_DEBUG"' in gradle
    assert 'manifestPlaceholders["adInspectorDebugEnabled"]' in gradle

    activity = (
        ROOT / "app/src/main/java/com/parsfilo/contentapp/debug/AdInspectorDebugActivity.kt"
    ).read_text(encoding="utf-8")
    assert "BuildConfig.ENABLE_AD_INSPECTOR_DEBUG" in activity
    assert "isLaunchAction" in activity
    assert 'Log.e(TAG, "AD_INSPECTOR_ERROR")' in activity
    assert "sessionId" not in activity

    runner = (ROOT / "scripts/dev/open-ad-inspector.ps1").read_text(encoding="utf-8")
    assert "android.permission.DUMP" in runner
    assert "logcat -d -v epoch -s AdInspectorDebug" in runner
    assert "shell cmd package resolve-activity --brief -n" in runner
    assert "uiautomator dump $hierarchyPath" in runner
    assert "shell cat $hierarchyPath" in runner
    assert "$launchText -match 'Uygulamaya d?n|Return to app'" in runner
    assert "Closing the normal full-screen app-open ad" in runner
    assert "shell input keyevent KEYCODE_BACK" in runner
    assert "$packageDetailsText = $packageDetails -join [Environment]::NewLine" in runner
    assert "$shellPackageText = $shellPackage -join [Environment]::NewLine" in runner
    assert "Ad units|Adapters|Privacy" in runner
    assert "AD_INSPECTOR_OPEN_REQUESTED" not in runner
    assert "sessionId" not in runner

    for flavor in ("namazsurelerivedualarsesli", "ismiazamduasi"):
        manifest = (ROOT / f"app/src/{flavor}/AndroidManifest.xml").read_text(
            encoding="utf-8"
        )
        assert 'android:enabled="' + '$' + '{adInspectorDebugEnabled}"' in manifest
        assert 'android:permission="android.permission.DUMP"' in manifest


def test_ad_inspector_opaque_android_webview_requires_visual_review_not_success() -> None:
    runner = (ROOT / "scripts/dev/open-ad-inspector.ps1").read_text(encoding="utf-8")
    # On Android 9, UIAutomator exposes the Google Ads inspector as a bare WebView.
    # The runner must neither claim the Inspector passed nor report a proven SDK failure.
    assert 'android.webkit.WebView' in runner
    assert '$opaqueWebViewSamples' in runner
    assert '$uiDumpFailures' in runner
    assert '$uiDumpFailures -ge 3' in runner
    assert 'AD_INSPECTOR_VISUAL_REVIEW_REQUIRED' in runner
    assert 'AD_INSPECTOR_AUTOMATION_INCONCLUSIVE' in runner
    assert 'exit 2' in runner
    assert 'AD_INSPECTOR_AUTOMATION_PASSED' in runner
    assert 'No successful Ad Inspector UI verification can be inferred' in runner
    assert 'shell am start -n $mainComponent' in runner
    assert "$mainStartExitCode = $LASTEXITCODE" in runner
    assert "$ErrorActionPreference = 'Continue'" in runner
    assert "$ErrorActionPreference = $previousErrorActionPreference" in runner


def main() -> int:
    tests = [value for key, value in globals().items() if key.startswith("test_") and callable(value)]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
