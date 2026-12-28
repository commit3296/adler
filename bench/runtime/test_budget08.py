"""Recheck stage 08 evidence without starting any process or timing CI."""
import json
from pathlib import Path
import unittest

import budget08


ROOT = Path(__file__).resolve().parents[2] / "docs/evidence/v0.21.0/stage08"


def load(name):
    return json.loads((ROOT / (name + ".json")).read_bytes())


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.reads = load("reads")
        self.saves = load("saves")

    def test_published_receipts(self):
        result = budget08.compare(self.reads, self.saves, load("retry"))
        self.assertEqual(result, load("budget"))
        self.assertIn("shared_host", result["blockers"])
        self.assertEqual(result["decision"], "retain_safe_reader")

    def test_incomplete_disables_claims(self):
        self.saves.update(complete=False, timeouts=1)
        self.reads["isolated"] = self.saves["isolated"] = True
        result = budget08.compare(self.reads, self.saves)
        self.assertEqual(result["blockers"], ["incomplete_or_timeout"])
        self.assertEqual(result["comparisons"], [])

    def test_mismatched_input(self):
        self.reads["fixture"]["fixture_sha256"] = "changed"
        with self.assertRaisesRegex(ValueError, "input"):
            budget08.compare(self.reads, self.saves)

    def test_mismatched_build(self):
        self.saves["builds"]["candidate"]["core_features"].append("other")
        with self.assertRaisesRegex(ValueError, "builds"):
            budget08.compare(self.reads, self.saves)

    def test_nearest_rank(self):
        self.assertEqual(budget08.stats([{"ms": t} for t in range(41, 0, -1)], "ms"),
                         {"median": 21, "p95": 39, "max": 41})

    def test_phase_summary(self):
        for name in ("phases", "phases-repeat"):
            with self.subTest(name=name):
                self.check_profile(load(name))

    def check_profile(self, profile):
        self.assertEqual(profile["fixture_sha256"], budget08.history08.DIGEST)
        self.assertEqual((profile["warmup"], profile["samples"]), (3, 41))
        self.assertEqual(set(profile["phases"]), {
            "enumeration", "file_io", "json_decode", "typed_decode", "validation",
            "integrity", "derived_evidence", "execution", "revision", "projection_and_drop",
            "sort_listing", "merge", "sort_web", "serialization", "total"})
        for phase, published in profile["phases"].items():
            stats = budget08.stats(profile["samples_ns"], phase)
            self.assertEqual(published, {"median_ns": stats["median"], "p95_ns": stats["p95"]})

    def test_retry_cannot_erase_original_timeout(self):
        retry = load("retry")
        self.reads["isolated"] = self.saves["isolated"] = retry["isolated"] = True
        result = budget08.compare(self.reads, self.saves, retry)
        self.assertIn("incomplete_or_timeout", result["blockers"])
        self.assertEqual(result["excluded_rounds"][0]["round"], 3)
        self.assertEqual(result["decision"], "retain_safe_reader")

    def test_reject_changed_retry(self):
        retry = load("retry")
        retry["binaries"]["candidate"]["sha256"] = "changed"
        with self.assertRaisesRegex(ValueError, "retry mismatch"):
            budget08.compare(self.reads, self.saves, retry)

    def test_reject_damaged_samples(self):
        self.reads["rounds"][0]["samples"]["candidate"]["warm_get"][0]["run"] = 5
        with self.assertRaisesRegex(ValueError, "duplicate read"):
            budget08.compare(self.reads, self.saves)
