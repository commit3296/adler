"""Cross-check the stage 06 adapter, pinned results and decision review."""

import copy
import json
import unittest

import lab06 as lab


class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.groups = lab.datasets()
        cls.old = lab.read_baseline()
        cls.report = json.loads((lab.ROOT / "docs/evidence/v0.21.0/stage06.json").read_text())
        cls.current = {
            section: [dict(r["candidate"], id=r["id"], fixture_sha256=r["fixture_sha256"])
                      for r in cls.report[section]["transitions"]]
            for section in lab.SECTIONS
        }

    def test_label_blind_adapter(self):
        controls = self.groups["response_controls"]
        self.assertEqual(len(controls), 30)
        for row in controls:
            self.assertEqual(set(row["fixture"]), {"signals", "username", "status", "body", "final_url"})
            self.assertEqual(row["fixture_sha256"], lab.cohort06.sha256(row["fixture"]))
        one = 'CONTROL_JSON=["found"]'
        self.assertEqual(lab.parse_controls(one, controls[:1])[0]["outcome"], "found")
        for bad in ("", one, one + "\n" + one, "CONTROL_JSON=[", 'CONTROL_JSON=["bad"]'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                lab.parse_controls(bad, controls)

    def test_baseline_bound_and_complete(self):
        lab.validate_baseline(self.old, self.groups)
        for field in ("binding", *lab.SECTIONS):
            changed = copy.deepcopy(self.old)
            if field == "binding":
                changed[field]["commit"] = "0" * 40
            else:
                changed[field].pop()
            with self.assertRaises(ValueError):
                lab.validate_baseline(changed, self.groups)

    def test_all_published_transitions_reconcile(self):
        report = lab.paired(self.groups, self.old, self.current)
        self.assertEqual(report, self.report)
        self.assertFalse(report["violations"])
        self.assertFalse(any(report["split_intersections"].values()))
        for section, size, reviewed in (("response_controls", 30, 0), ("saved_projections", 220, 100)):
            result = report[section]
            self.assertEqual(len(result["transitions"]), size)
            self.assertEqual(len(result["reviewed_ids"]), reviewed)
            self.assertEqual(result["reviewed_ids"], result["review_required"])
            self.assertEqual(result["execution"]["candidate"]["definite_when_abstention_required"], 0)

    def test_unreviewed_reason_and_missing_fix_block(self):
        current = copy.deepcopy(self.current)
        for row in current["saved_projections"]:
            if row["reason"] in ("scheduler_closed", "invalid_saved_outcome"):
                row["reason"] = "other"
        report = lab.paired(self.groups, self.old, current)
        self.assertTrue(any("decision review" in v for v in report["violations"]))
        self.assertFalse(report["saved_projections"]["reviewed_ids"])
