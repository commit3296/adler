"""Offline accounting tests using only invented labels and saved result files."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import analyze


class ScoreTests(unittest.TestCase):
    def test_every_label_is_counted_once_and_errors_are_a_subset(self):
        truth = {
            ("a", "A"): "found", ("a", "B"): "found",
            ("a", "C"): "notfound", ("a", "D"): "notfound",
            ("a", "E"): "found", ("a", "F"): "notfound",
            ("a", "G"): "notfound", ("b", "A"): "found",
            ("c", "A"): "found", ("c", "C"): "notfound",
        }
        runs = {
            "a": {"verdicts": {"A": "found", "B": "notfound", "C": "found",
                               "D": "notfound", "E": "uncertain", "F": None}},
            "c": {"error": "failed", "verdicts": {}},
        }
        s = analyze.score(truth, runs)
        self.assertEqual(s["total"], len(truth))
        self.assertEqual([s[k] for k in ("tp", "fn", "fp", "tn")], [1, 1, 1, 1])
        self.assertEqual((s["decided"], s["uncertain"], s["missing"]), (4, 1, 5))
        self.assertEqual(s["errored"], 2)
        self.assertEqual(s["total"], s["decided"] + s["uncertain"] + s["missing"])
        self.assertEqual(s["coverage"], 4 / 10)
        self.assertEqual(s["positive_coverage"], 2 / 5)
        self.assertEqual(s["negative_coverage"], 2 / 5)
        self.assertEqual(s["false_positive_rate"], 0.5)
        self.assertEqual(s["precision"], 0.5)
        self.assertEqual(s["recall"], 0.5)

    def test_undefined_rate_is_distinct_from_zero(self):
        truth = {("a", "A"): "found", ("a", "B"): "notfound"}
        s = analyze.score(truth, {"a": {"verdicts": {"A": "found", "B": "uncertain"}}})
        self.assertEqual(s["precision"], 1.0)
        self.assertEqual(s["positive_coverage"], 1.0)
        self.assertEqual(s["negative_coverage"], 0.0)
        self.assertIsNone(s["false_positive_rate"])
        self.assertIsNone(s["mean_wall_seconds"])
        self.assertEqual(analyze.fmt_pct(s["false_positive_rate"]), "—")
        self.assertEqual(analyze.fmt_pct(0.0), "0.0%")
        s = analyze.score({("a", "A"): "found"}, {})
        self.assertIsNone(s["negative_coverage"])
        self.assertIsNone(s["precision"])
        self.assertIsNone(s["recall"])

    def test_timings_use_each_matched_success_once(self):
        truth = {(u, s): "found" for u in "abcdef" for s in "AB"}
        runs = {
            "a": {"verdicts": {"A": "found", "B": "found"}, "wall_clock_seconds": 1},
            "b": {"verdicts": {"A": "uncertain"}, "wall_clock_seconds": 3},
            "c": {"verdicts": {"A": None}, "wall_clock_seconds": 99},
            "d": {"verdicts": {"Z": "found"}, "wall_clock_seconds": 99},
            "e": {"error": "failed", "wall_clock_seconds": 99},
            "f": {"verdicts": {"A": "notfound"}},
            "z": {"verdicts": {"A": "found"}, "wall_clock_seconds": 99},
        }
        s = analyze.score(truth, runs)
        self.assertEqual(s["users_scored"], 2)
        self.assertEqual(s["mean_wall_seconds"], 2.0)

    def test_direct_scoring_rejects_invalid_labels_and_verdicts(self):
        with self.assertRaisesRegex(ValueError, "invalid truth label"):
            analyze.score({("a", "A"): "invalid"}, {})
        with self.assertRaisesRegex(ValueError, "invalid verdict"):
            analyze.score({("a", "A"): "found"}, {"a": {"verdicts": {"A": "invalid"}}})
        with self.assertRaisesRegex(ValueError, "no labelled"):
            analyze.score({}, {})


class FileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.truth = root / "cases.tsv"
        self.truth.write_text("# Test\na\tA\tfound\nb\tB\tnotfound\n")
        self.results = root / "results" / "adler"
        self.results.mkdir(parents=True)
        self.report = root / "report.md"
        self.enterContext(patch.multiple(
            analyze, GROUND_TRUTH=self.truth, RESULTS_DIR=self.results.parent, REPORT_PATH=self.report,
        ))

    def test_malformed_and_duplicate_truth_rows_include_line_number(self):
        for row in ("a\tA", "x\t\tfound", "\tx\tfound", "x\tX\tinvalid", "a\tA\tnotfound"):
            with self.subTest(row=row):
                self.truth.write_text("# Test\na\tA\tfound\n" + row + "\n")
                with self.assertRaisesRegex(ValueError, "cases.tsv:3:"):
                    analyze.read_ground_truth()

    def test_rejects_corrupt_wrong_tool_and_duplicate_results(self):
        path = self.results / "a.json"
        for text in (
            "{", "[]", "{}", '{"username":"a"}', '{"username":"a","verdicts":[]}',
            '{"username":"a","verdicts":{},"tool":"other"}',
            '{"username":"a","verdicts":{"A":"invalid"}}',
            '{"username":"a","verdicts":{"A":"found","A":"notfound"}}',
            '{"username":"a","username":"b","verdicts":{}}',
        ):
            with self.subTest(text=text):
                path.write_text(text)
                with self.assertRaisesRegex(ValueError, "a.json"):
                    analyze.gather_tool_results("adler")
        path.write_text('{"username":"a","verdicts":{}}')
        (self.results / "copy.json").write_bytes(path.read_bytes())
        with self.assertRaisesRegex(ValueError, "duplicate result"):
            analyze.gather_tool_results("adler")

    def test_rejects_invalid_timing(self):
        for elapsed in (-1, True, "1", float("inf"), float("nan")):
            with self.subTest(elapsed=elapsed):
                data = {"username": "a", "verdicts": {}, "wall_clock_seconds": elapsed}
                (self.results / "a.json").write_text(json.dumps(data))
                with self.assertRaisesRegex(ValueError, "wall_clock_seconds|invalid JSON constant"):
                    analyze.gather_tool_results("adler")

    def test_unreadable_result_cannot_replace_an_existing_report(self):
        self.report.write_text("previous report")
        (self.results / "bad.json").mkdir()
        with redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(analyze.main(), 2)
        self.assertIn("bad.json", stderr.getvalue())
        self.assertEqual(self.report.read_text(), "previous report")

    def test_empty_run_is_explicit_and_fails(self):
        with redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(analyze.main(), 2)
        self.assertIn("no matching verdicts", stderr.getvalue())
        self.assertIn("| **adler** | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 0 |", self.report.read_text())

    def test_report_shows_error_subset_and_timing_support_without_reading_raw(self):
        (self.results / "a.raw.json").write_text("unparsed")
        (self.results / "a.json").write_text(
            '{"username":"a","verdicts":{"A":"found"},"wall_clock_seconds":2}')
        (self.results / "b.json").write_text('{"username":"b","error":"failure"}')
        with redirect_stdout(io.StringIO()):
            self.assertEqual(analyze.main(), 0)
        report = self.report.read_text()
        self.assertIn("| Missing | Errors |", report)
        self.assertIn("| **adler** | 2 | 1 | 1 | 0 | 0 | 0 | 0 | 1 | 1 |", report)
        self.assertIn("| **adler** | 50.0% | 100.0% (1/1) | 0.0% (0/1) |", report)
        self.assertIn("| 100.0% | 100.0% | — | 1 | 2.00s |", report)


if __name__ == "__main__":
    unittest.main()
