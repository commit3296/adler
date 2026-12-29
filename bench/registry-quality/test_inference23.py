"""Fictional component-level inputs. No panel labels or service requests."""
import unittest
from unittest.mock import patch

import design23
import inference23 as gate


def fictional():
    rows = []
    for stratum, size in zip(design23.STRATA, [10, 200, 200], strict=True):
        for reference in ("present", "absent"):
            for i in range(size):
                key = str(len(rows))
                if reference == "present":
                    before = "found" if i % 10 == 0 else "uncertain"
                    after = "found" if i % 10 < 8 else "uncertain"
                else:
                    before = "found" if i % 10 < 8 else "not_found"
                    after = "found" if i % 10 == 0 else "not_found"
                rows.append(dict(id=key, site=key, group=key, reference=reference, stratum=stratum,
                                 baseline=before, candidate=after, answerable=True))
    return rows


class InferenceTests(unittest.TestCase):
    def setUp(self):
        self.rows = fictional()
        frame = {r["site"]: ("fictional", r["stratum"]) for r in self.rows}
        self.enterContext(patch.object(design23, "population", return_value=frame))
        self.support = design23.support(self.rows)

    def test_empty(self):
        result = gate.analyze([], design23.support([]))
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertFalse(result["gain_proven"])
        for table in [result["overall"], *result["by_stratum"].values()]:
            self.assertEqual(table["groups"], 0)
            for pair in table["paired"].values():
                self.assertEqual(pair, dict(delta=None, lower=None, upper=None, reason="undefined"))

    def test_complete_paired_gain_and_guardrails(self):
        result = gate.analyze(self.rows, self.support)
        self.assertEqual(result["status"], "gain", result["reasons"])
        self.assertTrue(result["gain_proven"])
        overall = result["overall"]
        self.assertEqual(overall["paired"]["recall"]["delta"], .7)
        self.assertGreater(overall["paired"]["recall"]["lower"], .02)
        self.assertLess(overall["paired"]["false_positive_rate"]["upper"], .02)
        self.assertEqual(overall["transitions"]["gains"], 574)
        # Check all strict boundaries without bootstrapping anew.
        strata = result["by_stratum"]
        for table, metric, field, value in (
                (overall, "recall", "lower", .02),
                (overall, "false_positive_rate", "upper", .02),
                (strata["ranked"], "decision_coverage", "lower", -.03),
                (strata["unranked_tagged"], "recall", "lower", -.03)):
            with patch.dict(table["paired"][metric], {field: value}):
                self.assertEqual(gate._decision(self.rows, self.support, overall, strata)[0], "inconclusive")
        with patch.dict(overall["required_abstentions"], new_violations=1):
            self.assertEqual(gate._decision(self.rows, self.support, overall, strata)[0], "regression")
        with patch.dict(overall["required_abstentions"], unknown=1):
            self.assertEqual(gate._decision(self.rows, self.support, overall, strata)[0], "insufficient_evidence")

    def test_can_detect_decline_and_ties(self):
        with patch.object(gate, "DRAWS", 400):
            for row in self.rows:
                row["baseline"], row["candidate"] = row["candidate"], row["baseline"]
            self.assertEqual(gate.analyze(self.rows, self.support)["status"], "regression")
            for row in self.rows:
                row["candidate"] = row["baseline"]
            result = gate.analyze(self.rows, self.support)
            self.assertEqual(result["status"], "tie")
            self.assertEqual(result["overall"]["paired"]["recall"]["reason"], "degenerate")
            self.assertFalse(result["gain_proven"])

    def test_order_invariant_sparse_and_boundary_rates(self):
        rows = self.rows[:10] + self.rows[10:19]
        support = design23.support(rows)
        first = gate.analyze(rows, support)
        self.assertEqual(first, gate.analyze(reversed(rows), support))
        self.assertFalse(first["gain_proven"])
        self.assertEqual(first["overall"]["paired"]["false_positive_rate"]["reason"], "sparse")
        for row in rows:
            row["candidate"] = "found"
        pair = gate.analyze(rows, support)["overall"]["paired"]["recall"]
        self.assertEqual(pair["reason"], "boundary")
        self.assertIsNone(pair["lower"])

    def test_failed_pair_kept_and_required_abstention_violations(self):
        rows = self.rows[:3]
        rows[0].update(baseline="failed", candidate="missing")
        rows[1].update(answerable=False)
        result = gate.analyze(rows, design23.support(rows))
        self.assertEqual(result["status"], "incomplete_pairs")
        table = result["overall"]
        self.assertEqual(table["candidate"]["rates"]["recall"]["denominator"], 3)
        self.assertEqual(table["required_abstentions"]["new_violations"], 1)

    def test_support_or_stratum_tampering_and_group_reuse(self):
        rows = self.rows[:3]
        support = design23.support(rows)
        with self.assertRaises(ValueError):
            gate.analyze(rows, dict(support, sufficient=True))
        with patch.dict(rows[0], stratum="unranked_tagged"), self.assertRaises(ValueError):
            gate.analyze(rows, support)
        rows[0]["group"] = rows[1]["group"]
        with self.assertRaises(ValueError):
            gate.analyze(rows, design23.support(rows))
