#!/usr/bin/env python3
"""Safety regression tests for the pre-publish AAB Firebase resource gate."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch

import yaml

from verify_release_aab_firebase import (
    audit_flavors, inspect_release_aab, parse_bundle_resources, parse_flavors,
)
from verify_play_generated_apk import validate_firebase_resources

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = {
    "appId": "1:123456789:android:a1b2c3d4e5f6",
    "projectId": "sample-firebase-project",
}
VALUES = {
    "google_app_id": EXPECTED["appId"],
    "project_id": EXPECTED["projectId"],
    "gcm_defaultSenderId": "123456789",
    "google_api_key": "AIza" + "X" * 35,
    "google_storage_bucket": "sample.appspot.com",
    "firebase_database_url": "https://sample.example.invalid",
    "admob_app_id": "ca-app-pub-1234567890123456~1234567890",
    "web_client_id": "123456789-sample.apps.googleusercontent.com",
}


def sample() -> str:
    return "\n".join(
        f"0x7F120{i:03X} - string/{name}\n"
        f'  (default) - [STR] {json.dumps(value)}'
        for i, (name, value) in enumerate(VALUES.items())
    ) + "\n"


def reject(fn) -> None:
    try:
        fn()
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def check(text: str) -> None:
    validate_firebase_resources(parse_bundle_resources(text), EXPECTED)


def test_all_firebase_resources_pass_exactly_once() -> None:
    records = parse_bundle_resources(sample())
    assert set(records) == set(VALUES)
    assert all(v == [("", VALUES[k])] for k, v in records.items())
    assert all(v == "verified" for v in validate_firebase_resources(records, EXPECTED).values())


def test_reject_any_locale_override_even_if_value_matches() -> None:
    for lang in ("tr", "en", "zh-CN", "fr"):
        value = json.dumps(VALUES["google_app_id"])
        text = sample().replace(
            f'  (default) - [STR] {value}\n',
            f'  (default) - [STR] {value}\n  locale: "{lang}" - [STR] {value}\n', 1,
        )
        reject(lambda text=text: check(text))


def test_reject_legacy_firebase_project_and_wrong_app() -> None:
    reject(lambda: check(sample().replace(EXPECTED["appId"], "1:987654321:android:other")))
    reject(lambda: check(sample().replace(EXPECTED["projectId"], "legacy-firebase")))


def test_reject_duplicate_or_nonstring_default() -> None:
    app = json.dumps(EXPECTED["appId"])
    reject(lambda: check(sample().replace(
        f'  (default) - [STR] {app}',
        f'  (default) - [STR] {app}\n  (default) - [STR] {app}',
    )))
    reject(lambda: check(sample().replace(
        f'  (default) - [STR] {app}', "  (default) - [REF] @string/elsewhere",
    )))


def test_reject_optional_field_with_bad_localized_value() -> None:
    reject(lambda: check(sample().replace(
        '  (default) - [STR] "sample.appspot.com"',
        '  (default) - [STR] "sample.appspot.com"\n'
        '  locale: "tr" - [REF] @string/other_bucket',
    )))


def test_reject_missing_required_resource_and_invalid_key() -> None:
    marker = f'  (default) - [STR] {json.dumps(EXPECTED["appId"])}'
    reject(lambda: check(sample().replace(marker, "")))
    reject(lambda: check(sample().replace(VALUES["google_api_key"], "not-a-key")))


def test_no_firebase_raw_values_in_validation_result() -> None:
    data = validate_firebase_resources(parse_bundle_resources(sample()), EXPECTED)
    assert VALUES["google_api_key"] not in repr(data)


def test_flavor_args_fail_closed() -> None:
    assert parse_flavors("amenerrasulu, ayetelkursi") == ["amenerrasulu", "ayetelkursi"]
    for bad in ("", ",", "amenerrasulu,", "amenerrasulu,amenerrasulu",
                "../other", "amenerrasulu;echo X", "UPPER"):
        reject(lambda bad=bad: parse_flavors(bad))


def test_mocked_bundletool_checks_all_built_aabs_without_secrets() -> None:
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        path = base / "bundle" / "amenerrasuluRelease"
        path.mkdir(parents=True)
        (path / "only.aab").write_bytes(b"test-aab")
        conf = base / "firebase-apps.json"
        conf.write_text(json.dumps({"amenerrasulu": EXPECTED}), encoding="utf-8")
        cmd_result = subprocess.CompletedProcess([], 0, sample(), "")
        with patch("verify_release_aab_firebase.check_bundletool") as hash_check, \
             patch("verify_release_aab_firebase.subprocess.run", return_value=cmd_result) as run:
            assert audit_flavors(base / "bundletool.jar", "amenerrasulu",
                                 base / "bundle", config_path=conf) == 1
            assert hash_check.call_count == 1
            assert run.call_count == 1
            command = run.call_args.args[0]
            assert command[:3] == ["java", "-jar", str(base / "bundletool.jar")]
            assert "--values" in command
        reject(lambda: audit_flavors(base / "bundletool.jar",
                                     "missing", base / "bundle", conf))


def test_no_raw_output_on_dump_failure() -> None:
    with tempfile.TemporaryDirectory() as folder:
        aab = Path(folder) / "release.aab"
        aab.write_bytes(b"placeholder")
        failure = subprocess.CompletedProcess([], 1, "", "sensitive-output")
        with patch("verify_release_aab_firebase.subprocess.run", return_value=failure):
            try:
                inspect_release_aab(Path(folder) / "jar", aab, EXPECTED)
            except ValueError as e:
                assert "sensitive-output" not in str(e)
            else:
                raise AssertionError("expected failure")


def test_release_workflow_fail_closed_before_play_upload() -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
    build_steps = workflow["jobs"]["build-release"]["steps"]
    def idx(label):
        return next(i for i, step in enumerate(build_steps) if step.get("name") == label)
    gate_name = "Verify compiled release AAB Firebase identities before Play upload"
    gate = build_steps[idx(gate_name)]
    assert idx("Build AABs") < idx(gate_name) < idx("Upload build outputs")
    assert not gate.get("continue-on-error", False)
    assert "inputs.do_publish" in gate["if"] and "inputs.do_internal_test" in gate["if"]
    assert "verify_release_aab_firebase.py" in gate["run"]
    assert "sha256sum --check --status" in gate["run"]
    assert "378b5434cd1378bef6b2bc527b8c7f0ff2584b273830335bce54d6d0813c8584" in gate["run"]
    assert "bundletool-all-1.18.2.jar" in gate["run"]
    assert workflow["jobs"]["publish-play"]["needs"] == ["build-release", "resolve-flavors"]
    security = yaml.safe_load((ROOT / ".github/workflows/security.yml").read_text(encoding="utf-8"))
    audit = next(s for s in security["jobs"]["workflow-audit"]["steps"]
                 if s.get("name") == "Test PR impact and release safety contracts")
    assert "verify_release_aab_firebase_test.py" in audit["run"]


def test_compiled_bundle_ad_resource_locales_and_unknown_configs():
    from compiled_ad_resources import AD_RESOURCE_FIELDS, expected_ad_resources, validate_ad_resources
    expected = expected_ad_resources("amenerrasulu")
    raw = "\n".join(
        f"0x7f180{i:03x} - string/{name}\n  (default) - [STR] {json.dumps(value)}"
        for i, (name, value) in enumerate(expected.items())
    )
    assert len(validate_ad_resources(parse_bundle_resources(raw, AD_RESOURCE_FIELDS), expected)) == 20
    last = list(expected)[-1]
    for extra in (
        '  locale: "tr" - [STR] "old"',
        '  locale: "en" - [REF] @string/other',
        '  density: 320 - [STR] "unknown"',
        f'  (default) - [STR] {json.dumps(expected[last])}',
    ):
        reject(lambda extra=extra: validate_ad_resources(
            parse_bundle_resources(raw + "\n" + extra, AD_RESOURCE_FIELDS), expected))


def test_internal_and_attested_aab_gates_precede_artifact_preparation():
    for file, prepare in (
        ("play-internal.yml", "Prepare exact AAB and checksum"),
        ("release-attested.yml", "Prepare AAB and checksum"),
    ):
        workflow = yaml.safe_load((ROOT / ".github/workflows" / file).read_text(encoding="utf-8"))
        steps = next(job["steps"] for job in workflow["jobs"].values()
                     if any(step.get("name") == prepare for step in job["steps"]))
        names = [step.get("name") for step in steps]
        gate = names.index("Verify compiled release AAB Firebase and AdMob resources")
        assert gate < names.index(prepare)
        assert not steps[gate].get("continue-on-error", False)
        assert "sha256sum --check --status" in steps[gate]["run"]
        assert "verify_release_aab_firebase.py" in steps[gate]["run"]


def main() -> int:
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
