"""Counterexamples to equal-count comparisons and stale baseline receipts."""
import copy
import unittest

import baseline23 as b


class BaselineTests(unittest.TestCase):
    def test_swaps_and_revisions_do_not_hide_in_the_total(self):
        revisions = {"A": "one", "B": "two", "C": "one"}
        expected = b.cohort(revisions, ["A", "B"])
        for actual in [b.cohort(revisions, ["B", "C"]),
                       b.cohort(dict(revisions, A="three"), ["A", "B"])]:
            self.assertEqual(expected["count"], actual["count"])
            with self.assertRaises(ValueError):
                b.verify(actual, expected)
        self.assertEqual(b.cohort(revisions, ["B", "A"]), expected)

    def test_population_churn(self):
        before = b.index([("A", "1"), ("B", "2"), ("C", "3")])
        after = b.index([("A", "1"), ("B", "4"), ("D", "5"), ("E", "6")])
        report = b.compare_views(before, after)
        self.assertEqual({k: v["count"] for k, v in report.items()},
                         dict(fixed=3, full=4, joined=2, exited=1, changed=1, unchanged=1))
        self.assertEqual(report["exited"], b.cohort(before, ["C"]))

    def test_ambiguous_and_missing_join_keys(self):
        for pair in [("A", "1"), ("A", "2"), ("", "3"), ("C", "")]:
            with self.assertRaises(ValueError):
                b.index([("A", "1"), pair])

    def test_missing_case_and_stale_receipts(self):
        receipt = b.read_json(b.RECEIPT)
        for field in ("protocol_sha256", "inputs", "review", "binary_sha256", "selections"):
            changed = copy.deepcopy(receipt)
            if field == "selections":
                changed[field].pop()
            else:
                changed[field] = None
            with self.assertRaises(ValueError):
                b.verify(changed, receipt)

    def test_unavailable_is_not_zero_accuracy(self):
        receipt = b.read_json(b.RECEIPT)
        panel = receipt["independent"]
        self.assertEqual(panel["status"], "unavailable")
        self.assertIs(panel["claims_allowed"], False)
        self.assertEqual(panel["observations"], 0)
        self.assertEqual(panel["metrics"], dict.fromkeys(
            ["precision", "recall", "false_positive_rate", "decision_coverage", "representation"]))
        self.assertEqual(receipt["scopes"]["custom"]["lineage"], "unknown")
