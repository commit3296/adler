"""No network or Cargo required for policy mutation tests."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from claim_fixtures import evidence as write_evidence
from review21 import check_decisions, decisions, metadata, reconcile


class PolicyReview(unittest.TestCase):
    def setUp(self):
        self.entries = {
            "base-a": {"rule_revision": "r1", "disposition": "default"},
            "base-b": {"rule_revision": "r2", "disposition": "restricted"},
        }
        self.report = ("raw base-a unsupported\nraw base-b conflict\ndefault base-a r1\n"
                       "enabled base-a r1\nenabled base-b r2\nbase_default base-a r1\n")

    def test_exact_runtime_membership_and_revision(self):
        self.assertEqual(reconcile(self.entries, self.report)["base-a"], "unsupported")
        for mutation in [self.report.replace("default base-a r1", "default base-b r2"),
                         self.report.replace("enabled base-b r2", "enabled base-b r1"),
                         self.report + "enabled base-b r2\n", self.report.split("base_default")[0]]:
            with self.assertRaises(ValueError):
                reconcile(self.entries, mutation)

    def test_each_policy_requires_a_review(self):
        states = reconcile(self.entries, self.report)
        reviewed = decisions(self.entries, {"base-a"}, states)
        self.assertEqual(reviewed["base-a"][2:], ["block_plaintext", "quarantine_constraint"])
        self.assertEqual(reviewed["base-b"][-1], "withhold_example_pending_manual_review")
        for changed in [decisions(self.entries, {"base-b"}, states),
                        decisions(self.entries, {"base-a"}, dict.fromkeys(self.entries, "compiled"))]:
            with self.assertRaises(ValueError):
                check_decisions(changed, reviewed)
        self.entries["base-a"]["rule_revision"] = "r3"
        with self.assertRaises(ValueError):
            check_decisions(decisions(self.entries, {"base-a"}, states), reviewed)

    def test_dated_metadata_is_independent_of_maintenance_and_source(self):
        with TemporaryDirectory() as directory:
            evidence = Path(directory)
            base = dict(id="base-" + "a" * 24, rule_revision="b" * 64, upstream=None)
            roster = {base["id"]: base["rule_revision"]}
            stale = write_evidence(evidence, roster, kind="maintenance", observed="2025-01-01")
            recent = write_evidence(evidence, roster, kind="maintenance", observed="2025-12-31")
            expired = write_evidence(evidence, roster, observed="2025-01-01", expires="2026-01-01")
            current = write_evidence(evidence, roster, observed="2025-01-01", expires="2026-01-02")
            rows = [dict(base, maintenance=stale), dict(base, validation=expired),
                    dict(base, validation=current, maintenance=recent, upstream="source")]
            result = metadata(rows, date(2026, 1, 1), evidence)
            self.assertEqual(result["missing_attribution"], 2)
            self.assertEqual(result["maintenance"], dict(unknown=1, stale=1, recent=1))
            self.assertEqual(result["validation"], dict(unknown=1, expired=1, current=1))
            for change in [dict(rule_revision="old"), dict(date="2026-01-02")]:
                rows[2]["validation"] = dict(current, **change)
                with self.assertRaises(ValueError):
                    metadata(rows, date(2026, 1, 1), evidence)
