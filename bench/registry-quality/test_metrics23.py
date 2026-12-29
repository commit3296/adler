"""Stage 10 accounting on fictional outcome pairs only."""
from itertools import product
import json
import unittest

import metrics23 as m


def pair(reference, baseline, candidate=None):
    return dict(reference=reference, baseline=baseline,
                candidate=baseline if candidate is None else candidate)


class MetricTests(unittest.TestCase):
    def test_empty_and_zero_denominators(self):
        for side in m.SIDES:
            empty = m.measure([], side)
            self.assertEqual(empty["total"], 0)
            self.assertEqual(empty["rates"], dict.fromkeys(m.RATES, dict(
                numerator=0, denominator=0, value=None)))
            abstain = m.measure([pair("present", "uncertain"), pair("absent", "failed")], side)
            for name in ("precision", "conditional_error"):
                self.assertIsNone(abstain["rates"][name]["value"])
            for name in ("recall", "false_positive_rate", "decision_coverage"):
                self.assertEqual(abstain["rates"][name]["value"], 0)

    def test_missing_and_failed_stay_in_binary_denominators(self):
        rows = [pair(ref, outcome) for ref, outcome in product(m.REFERENCES, m.OUTCOMES)]
        rows.extend([pair("present", "found"), pair("absent", "missing")])
        counts = m.measure(iter(rows), "candidate")
        self.assertEqual((counts["tp"], counts["tn"], counts["fp"], counts["fn"]), (2, 1, 1, 1))
        self.assertEqual((counts["total"], counts["binary"], counts["indeterminate"]), (17, 12, 5))
        self.assertEqual((counts["decided"], counts["missing"], counts["failed"]), (5, 4, 3))
        self.assertEqual(counts["abstentions"], dict.fromkeys(m.REFERENCES, 1))
        self.assertEqual(counts["matrix"]["absent"]["missing"], 2)
        for name, (n, d) in dict(precision=(2, 3), recall=(2, 6), false_positive_rate=(1, 6),
                                 decision_coverage=(5, 12), conditional_error=(2, 5)).items():
            self.assertEqual(counts["rates"][name], dict(numerator=n, denominator=d, value=n / d))

    def test_indeterminate_does_not_change_any_rate(self):
        binary = [pair("present", "not_found", "found"), pair("absent", "found", "uncertain")]
        other = [pair("indeterminate", answer) for answer in m.OUTCOMES]
        for side in m.SIDES:
            self.assertEqual(m.measure(binary, side)["rates"], m.measure(binary + other, side)["rates"])
            self.assertTrue(all(v["value"] is None for v in m.measure(other, side)["rates"].values()))

    def test_paired_transitions_keep_ids_private(self):
        rows = [pair("present", "found", "uncertain"), pair("absent", "uncertain", "not_found"),
                pair("indeterminate", "found", "uncertain"), pair("absent", "found", "not_found"),
                pair("present", "failed", "missing"), pair("present", "uncertain")]
        rows[0]["id"] = "private-token"
        transitions = m.transitions(rows)
        self.assertEqual((transitions["changed"], transitions["gains"], transitions["losses"]), (5, 2, 1))
        self.assertEqual((transitions["into_uncertainty"], transitions["out_of_uncertainty"]), (2, 1))
        self.assertEqual(transitions["matrix"]["found"]["uncertain"], 2)
        self.assertEqual(transitions["matrix"]["failed"]["missing"], 1)
        self.assertEqual(sum(sum(v.values()) for v in transitions["matrix"].values()), len(rows))
        self.assertNotIn("private-token", json.dumps([transitions, m.measure(rows, "candidate")]))

    def test_unrecognized_or_implicit_states_fail(self):
        for row in (pair("disputed", "found"), pair("present", "mixed"), {"reference": "absent"},
                    pair("present", "failed", "unknown"), None):
            with self.subTest(row=row):
                with self.assertRaises(ValueError):
                    m.measure([row], "candidate")
                with self.assertRaises(ValueError):
                    m.transitions([row])
        with self.assertRaises(ValueError):
            m.measure([], "other")

    def test_inference_terms_reconcile_on_both_sides(self):
        rows = [pair(*triple) for triple in product(m.REFERENCES, m.OUTCOMES, m.OUTCOMES)]
        for side in m.SIDES:
            rates = m.measure(rows, side)["rates"]
            terms = [m.contributions(row, side) for row in rows]
            for name, rate in rates.items():
                self.assertEqual(sum(t[name][0] for t in terms), rate["numerator"])
                self.assertEqual(sum(t[name][1] for t in terms), rate["denominator"])
