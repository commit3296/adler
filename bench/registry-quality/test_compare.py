"""Offline comparisons use invented counts and no registry records."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from compare import compare, load


def report(**counts):
    return {
        "version": "fixture",
        "suite_sha256": "a" * 64,
        "metadata": {},
        "synthetic": dict({"tp": 8, "tn": 8, "fp": 1, "fn": 1,
                           "uncertain_positive": 1, "uncertain_negative": 1}, **counts),
    }


class ComparisonTests(unittest.TestCase):
    def test_same_and_improved(self):
        result = compare(report(), report())
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["synthetic_changes"], {})
        result = compare(report(), report(tp=10, fn=0, uncertain_positive=0))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["synthetic_changes"]["fn"]["delta"], -1)
        self.assertEqual(result["class_sizes"], {"positive": 10, "negative": 10})

    def test_each_regression_blocks_independently(self):
        # Aggregate error and abstention totals can hide opposite class trends.
        for changes, key in [
            (dict(fp=2, tn=7, fn=0, tp=9), "fp"),
            (dict(fn=2, tp=7, fp=0, tn=9), "fn"),
            (dict(uncertain_positive=2, fn=0), "uncertain_positive"),
            (dict(uncertain_negative=2, fp=0), "uncertain_negative"),
        ]:
            with self.subTest(key=key):
                result = compare(report(), report(**changes))
                self.assertEqual(result["status"], "regression")
                self.assertEqual(result["regressions"], [key])

    def test_equal_total_different_class_sizes(self):
        result = compare(report(), report(fp=2, tp=7))
        self.assertEqual(result["status"], "incomparable")
        self.assertEqual(len(result["reasons"]), 2)
        self.assertNotIn("synthetic_changes", result)

    def test_metadata_is_informational(self):
        before, after = report(), report()
        before["metadata"] = {"totals": {"entries": 5, "removed": 2}, "flag": True}
        after["metadata"] = {"totals": {"entries": 4, "new": 3}, "flag": False,
                             "totals/entries": 4, "label": "ignored"}
        result = compare(before, after)
        self.assertEqual(result["status"], "ok")
        changes = result["metadata_changes"]
        self.assertEqual(set(changes), {"/totals/entries", "/totals/removed",
                                       "/totals/new", "/totals~1entries"})
        self.assertEqual(changes["/totals/entries"]["delta"], -1)
        self.assertIsNone(changes["/totals/new"]["before"])
        self.assertIsNone(changes["/totals/removed"]["delta"])

    def test_reject_invalid_reports(self):
        missing = report()
        del missing["synthetic"]["fp"]
        invalid = [None, [], {}, missing, dict(report(), version=" "),
                   dict(report(), suite_sha256="g" * 64), dict(report(), metadata=[]),
                   dict(report(), synthetic=None), report(fp=-1), report(fn=True),
                   report(tp=1.0), report(uncertain_negative=None),
                   report(fn=0, tp=0, uncertain_positive=0)]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            for text in [json.dumps(obj) for obj in invalid] + [
                    "{", '{"x":1,"x":2}', json.dumps(dict(report(), extra=float("nan")))]:
                with self.subTest(text=text):
                    path.write_text(text, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        load(path)

    def test_cli_exit_codes_and_json(self):
        with tempfile.TemporaryDirectory() as directory:
            baseline = Path(directory) / "baseline.json"
            current = Path(directory) / "current.json"
            baseline.write_text(json.dumps(report()), encoding="utf-8")
            for data, code, status in [
                (report(), 0, "ok"),
                (report(tn=7, fp=2), 1, "regression"),
                (None, 2, "invalid"),
                (dict(report(), suite_sha256="b" * 64), 3, "incomparable"),
            ]:
                with self.subTest(status=status):
                    current.write_text(json.dumps(data), encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, Path(__file__).with_name("compare.py"), baseline, current],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, code, result.stderr)
                    self.assertEqual(json.loads(result.stdout)["status"], status)


if __name__ == "__main__":
    unittest.main()
