#!/usr/bin/env python3
"""Regression tests for runtime observability policy and release decisions."""

from __future__ import annotations

import copy
import unittest
from pathlib import Path

from runtime_health_policy import (
    evaluate_snapshot,
    load_json,
    parse_flavor_packages,
    validate_catalogs,
    validate_policy,
)

ROOT = Path(__file__).resolve().parents[2]


class RuntimeHealthPolicyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = load_json(ROOT / "config/runtime-observability-policy.json")
        self.flavors = parse_flavor_packages(ROOT / "buildSrc/src/main/kotlin/FlavorConfig.kt")
        self.snapshot = load_json(ROOT / "config/runtime-health-snapshot.example.json")
        self.example_snapshot = copy.deepcopy(self.snapshot)
        self.snapshot["synthetic"] = False
        self.snapshot["release_revision"] = "a" * 40
        self.snapshot["metric_evidence"] = self.valid_metric_evidence()

    def test_example_without_provenance_is_incomplete(self) -> None:
        result = evaluate_snapshot(self.policy, self.example_snapshot, self.flavors)
        self.assertEqual("incomplete", result["decision"])
        self.assertTrue(any("synthetic or example" in error for error in result["errors"]))

    def test_zero_failure_rate_requires_observed_attempts(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["metric_evidence"] = self.valid_metric_evidence()
        snapshot["metric_evidence"]["billing_verification_failure_rate"]["denominator"] = 0
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("incomplete", result["decision"])

    def test_failed_attempts_and_reported_rate_must_agree(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["metric_evidence"] = self.valid_metric_evidence()
        snapshot["metric_evidence"]["remote_config_failure_rate"]["numerator"] = 5
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("incomplete", result["decision"])

    def test_evidence_must_match_exact_release_version_and_source(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["metric_evidence"] = self.valid_metric_evidence()
        snapshot["metric_evidence"]["anr_rate"]["version_code"] = 62
        snapshot["metric_evidence"]["crash_rate"]["source"] = "ga4"
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("incomplete", result["decision"])

    def test_release_without_metric_evidence_is_incomplete(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        del snapshot["metric_evidence"]
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("incomplete", result["decision"])
        self.assertTrue(any("metric_evidence" in error for error in result["errors"]))

    def test_blank_report_reference_is_incomplete(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["metric_evidence"]["crash_rate"]["source_ref"] = " "
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("incomplete", result["decision"])

    def test_new_error_user_count_requires_deduplication(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["metric_evidence"]["new_error_affected_users"]["deduplicated"] = False
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("incomplete", result["decision"])

    def test_missing_single_metric_provenance_is_incomplete(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["metric_evidence"].pop("push_registration_failure_rate")
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("incomplete", result["decision"])

    def test_ad_no_fill_must_be_explicitly_excluded(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["metric_evidence"]["ad_technical_failure_rate"]["no_fill_excluded"] = False
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("incomplete", result["decision"])

    def test_unpaired_ump_cohort_is_incomplete(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["metric_evidence"]["ump_consent_failure_rate"]["paired"] = False
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("incomplete", result["decision"])

    def test_invalid_evidence_date_is_incomplete(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["metric_evidence"]["crash_rate"]["start_date"] = "2026-11-32"
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("incomplete", result["decision"])

    def test_invalid_and_missing_distinct_users_are_incomplete(self) -> None:
        for sample in (0, False, -1, None):
            with self.subTest(sample=sample):
                snapshot = copy.deepcopy(self.snapshot)
                snapshot["metric_evidence"]["crash_rate"]["sample_size"] = sample
                self.assertEqual(
                    "incomplete",
                    evaluate_snapshot(self.policy, snapshot, self.flavors)["decision"],
                )

    def test_synthetic_snapshot_never_promotes_with_plausible_evidence(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["synthetic"] = True
        self.assertEqual(
            "incomplete", evaluate_snapshot(self.policy, snapshot, self.flavors)["decision"]
        )

    def valid_metric_evidence(self):
        value = {}
        for metric, definition in self.policy["metrics"].items():
            entry = {
                "source": definition["source"],
                "source_ref": "test-verified-report",
                "version_code": self.snapshot["version_code"],
                "start_date": "2026-11-20",
                "end_date": "2026-11-21",
            }
            if metric in ("crash_rate", "anr_rate"):
                entry["sample_size"] = 100
            elif metric == "new_error_affected_users":
                entry["sample_size"] = 100
                entry["affected_users"] = self.snapshot["metrics"][metric]
                entry["deduplicated"] = True
            else:
                entry["denominator"] = 100
                entry["numerator"] = round(self.snapshot["metrics"][metric] * 100)
                entry["paired"] = True
                if metric == "ad_technical_failure_rate":
                    entry["no_fill_excluded"] = True
            value[metric] = entry
        return value

    def test_repository_policy_is_valid(self) -> None:
        self.assertEqual([], validate_policy(self.policy))

    def test_ga4_attempt_outcomes_are_authoritative_for_operational_rates(self) -> None:
        sources = (
            ("billing_purchase_verification_failure", "billing_verification_failure_rate"),
            ("push_registration_sync_failed", "push_registration_failure_rate"),
            ("remote_config_fetch_failure", "remote_config_failure_rate"),
        )
        for signal, metric in sources:
            with self.subTest(metric=metric):
                self.assertEqual(
                    "ga4_and_firebase_crashlytics",
                    self.policy["required_signals"][signal]["source"],
                )
                self.assertEqual(
                    "ga4_and_firebase_crashlytics",
                    self.policy["metrics"][metric]["source"],
                )

    def test_flavor_and_firebase_catalogs_match(self) -> None:
        firebase_apps = load_json(ROOT / "config/firebase-apps.json")
        self.assertEqual([], validate_catalogs(self.flavors, firebase_apps))
        self.assertEqual(17, len(self.flavors))

    def test_healthy_snapshot_is_healthy(self) -> None:
        result = evaluate_snapshot(self.policy, self.snapshot, self.flavors)
        self.assertEqual("healthy", result["decision"])
        self.assertEqual([], result["errors"])

    def test_watch_threshold_produces_watch(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["metrics"]["crash_rate"] = 0.005
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("watch", result["decision"])

    def test_hotfix_threshold_produces_hotfix(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["metrics"]["billing_verification_failure_rate"] = 0.05
        snapshot["metric_evidence"]["billing_verification_failure_rate"]["numerator"] = 5
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("hotfix", result["decision"])

    def test_rollback_has_priority_over_other_breaches(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["metrics"]["crash_rate"] = 0.006
        snapshot["metrics"]["anr_rate"] = 0.02
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("rollback", result["decision"])
        self.assertEqual("anr_rate", result["breaches"][1]["metric"])

    def test_invalid_rate_values_do_not_pass_release_gate(self) -> None:
        for value in (float("nan"), float("inf"), float("-inf"), -0.01, 1.01, True):
            with self.subTest(value=value):
                snapshot = copy.deepcopy(self.snapshot)
                snapshot["metrics"]["anr_rate"] = value
                result = evaluate_snapshot(self.policy, snapshot, self.flavors)
                self.assertEqual("incomplete", result["decision"])
                self.assertTrue(any("anr_rate" in error for error in result["errors"]))

    def test_invalid_affected_user_counts_do_not_pass_release_gate(self) -> None:
        for value in (-1, 1.5, float("nan"), float("inf")):
            with self.subTest(value=value):
                snapshot = copy.deepcopy(self.snapshot)
                snapshot["metrics"]["new_error_affected_users"] = value
                result = evaluate_snapshot(self.policy, snapshot, self.flavors)
                self.assertEqual("incomplete", result["decision"])

    def test_nonfinite_or_out_of_range_policy_thresholds_are_rejected(self) -> None:
        for invalid in (float("nan"), float("inf"), 1.1, -0.01):
            with self.subTest(value=invalid):
                policy = copy.deepcopy(self.policy)
                policy["metrics"]["anr_rate"]["rollback"] = invalid
                self.assertTrue(validate_policy(policy))

    def test_anr_one_percent_is_rollback_threshold(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["metrics"]["anr_rate"] = 0.01
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("rollback", result["decision"])

    def test_missing_metric_is_incomplete(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        del snapshot["metrics"]["remote_config_failure_rate"]
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("incomplete", result["decision"])
        self.assertTrue(result["errors"])

    def test_package_mismatch_is_incomplete(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["package_name"] = "com.parsfilo.wrong"
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("incomplete", result["decision"])

    def test_invalid_threshold_order_is_rejected(self) -> None:
        policy = copy.deepcopy(self.policy)
        policy["metrics"]["crash_rate"]["watch"] = 0.5
        errors = validate_policy(policy)
        self.assertTrue(any("thresholds must increase" in error for error in errors))

    def test_unknown_checkpoint_is_incomplete(self) -> None:
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["checkpoint_hours"] = 12
        result = evaluate_snapshot(self.policy, snapshot, self.flavors)
        self.assertEqual("incomplete", result["decision"])


if __name__ == "__main__":
    unittest.main()
