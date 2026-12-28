"""Validate public aggregates against the complete frozen lab inputs."""
import json
import unittest

import outcomes09 as report


class OutcomeReportTests(unittest.TestCase):
    def test_distinct_denominators_and_sealed_support(self):
        sections = report.sections()
        inv, results = sections["regressions"], sections["outcomes"]
        self.assertEqual((inv["denominator"], results["denominator"]), (18, 30))
        counts = {k: v["value"] for k, v in inv["metrics"].items()}
        self.assertEqual(counts, dict(passed=18, failed=0, unresolved=0, votes=12,
                                      votes_unresolved=4, votes_changed=0, saved_views=19,
                                      loopback=8, leaks=0))
        counts = {k: v["value"] for k, v in results["metrics"].items()}
        self.assertEqual((counts["present"], counts["absent"], counts["indeterminate"]), (10, 10, 10))
        self.assertEqual((counts["tp"], counts["tn"], counts["fp"], counts["fn"],
                          counts["abstained"]), (10, 10, 0, 0, 10))
        self.assertEqual((counts["primary"], counts["variants"], counts["returned"]), (180, 40, 220))
        self.assertEqual((counts["mixed_previous"], counts["mixed_current"]), (40, 0))
        self.assertEqual((counts["sealed_present"], counts["sealed_absent"],
                          counts["sealed_indeterminate"]), (30, 30, 30))
        self.assertEqual((counts["sealed_decided"], counts["sealed_gap"]), (20, 40))
        self.assertIsNone(counts["live_accuracy"])

    def test_no_case_text_or_handle_in_aggregate(self):
        exported = json.dumps(report.sections())
        for cases in report.lab06.datasets().values():
            for case in cases:
                self.assertNotIn(case["id"], exported)
                self.assertNotIn(case["fixture"]["username"], exported)
        self.assertNotIn(".invalid", exported)

    def test_changed_fixture_or_forged_totals(self):
        for change in ("binding", "fixture", "totals", "dropped", "private"):
            data = report._load(report.PAIRED)
            saved = data["saved_projections"]
            if change == "binding":
                data["binding"]["cohort_sha256"] = "0" * 64
            elif change == "fixture":
                saved["transitions"][0]["fixture_sha256"] = "0" * 64
            elif change == "totals":
                saved["execution"]["candidate"]["binary"]["decided"] += 1
            elif change == "dropped":
                saved["transitions"].pop()
            elif change == "private":
                saved["transitions"][0]["candidate"]["notes"] = "private"
            with self.subTest(change=change), self.assertRaises(ValueError):
                report._check_paired(data)

    def test_invalid_regression_receipts(self):
        for change in ("vote", "consumer", "manifest", "fixture", "omission", "leak"):
            votes, comparison, inv, previous, current = map(
                report._load, (report.VOTES, report.COMPARISON, report.INVARIANTS,
                               report.PREVIOUS, report.CANDIDATE))
            if change == "vote":
                comparison["unresolved"] = 0
            elif change == "consumer":
                inv["cases"][0]["consumers"].pop("web")
            elif change == "manifest":
                inv["manifest_sha256"] = "0" * 64
            elif change == "fixture":
                current["fixture_sha256"] = "0" * 64
            elif change == "omission":
                current["saved"].pop()
            elif change == "leak":
                current["redaction_leaks"] = 1
            with self.subTest(change=change), self.assertRaises(ValueError):
                report._check_regressions(votes, comparison, inv, previous, current)
