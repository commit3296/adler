"""End-to-end private accounting with fictional data only."""
from pathlib import Path
import tempfile
import unittest

import consent23
import panel23
from test_blind23 import case, vote
from test_consent23 import KEY, OFFERED, PAYLOAD, permission


class PanelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.vault = consent23.Vault(Path(tmp.name))
        p = permission()
        self.row = case(id=KEY, **{k: p[k] for k in consent23.BINDING})
        self.assertIsNone(self.vault.offer(KEY, p, PAYLOAD, OFFERED))

    def report(self, reviews, public=False):
        fn = panel23.aggregate if public else panel23.account
        return fn(self.vault.records(OFFERED), reviews, invited=1, as_of=OFFERED, prior=[])

    def test_pre_intake_cut(self):
        report = panel23.report()
        self.assertEqual(report["status"], "insufficient_evidence")
        self.assertEqual(report["eligible"], 1560)
        self.assertFalse(any(report["totals"]["counts"].values()))
        self.assertTrue(all(x is None for x in report["metrics"].values()))
        self.assertFalse(report["accuracy_dependent_changes_allowed"])
        panel23.verify(panel23.REPORT, report)

    def test_withdrawn_label_cannot_reenter(self):
        self.assertEqual(self.report([self.row])["counts"]["represented"], 1)
        self.vault.withdraw(KEY, OFFERED)
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.report([self.row])
        raw = self.report([])
        self.assertEqual(raw["counts"]["withdrawn"], 1)
        self.assertEqual(raw["support"]["groups"], 0)

    def test_suppress_entire_small_table(self):
        result = self.report([self.row], public=True)
        self.assertTrue(result["suppressed"])
        self.assertIsNone(result["totals"])
        self.assertNotIn(KEY, panel23.render(result))
        self.assertNotIn(self.row["site"], panel23.render(result))

    def test_stale_review_even_with_rebound_labels(self):
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.report([])
        self.row["snapshot_sha256"] = "0" * 64
        self.row["labels"] = [vote(self.row, "A"), vote(self.row, "B")]
        with self.assertRaisesRegex(ValueError, "permission mismatch"):
            self.report([self.row])

    def test_disputes_and_sanitization_excluded_from_support(self):
        self.row["labels"][1] = vote(self.row, "B", "absent")
        disputed = self.report([self.row])
        self.assertEqual(disputed["counts"]["disputed"], 1)
        self.assertEqual(disputed["reasons"], {"reference_disagreement": 1})
        self.assertEqual(disputed["support"]["groups"], 0)
        self.row.update(sanitization="affected", labels=[])
        excluded = self.report([self.row])
        self.assertEqual(excluded["counts"]["excluded"], 1)
        self.assertEqual(excluded["reasons"], {"sanitization_affected": 1})
        self.assertEqual(excluded["support"]["groups"], 0)
