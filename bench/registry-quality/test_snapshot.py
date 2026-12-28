"""Check the interface between the Rust test runner and the report generator."""
import json
from pathlib import Path
import tempfile
import unittest

from snapshot import parse_report, tagged_source
from test_compare import report


class SnapshotTests(unittest.TestCase):
    def test_output(self):
        fixture = report()
        counts = fixture["synthetic"]
        data = dict(counts, suite="votes-v1", total=12, cases=fixture["cases"])
        line = "QUALITY_JSON=" + json.dumps(data)
        self.assertEqual(parse_report(f"running 1 test\n{line}\n.\n"), (counts, data["cases"]))
        for output in ("", line + "\n" + line, "QUALITY_JSON={}",
                       "QUALITY_JSON=" + json.dumps(counts),
                       "QUALITY_JSON=" + json.dumps(dict(data, tp=True)),
                       "QUALITY_JSON=" + json.dumps(dict(data, total=11)),
                       "QUALITY_JSON=" + json.dumps(dict(data, cases=[]))):
            with self.assertRaises(ValueError):
                parse_report(output)

    def test_only_release_tags(self):
        with tempfile.TemporaryDirectory() as root:
            for value in ("main", "--all", "../v0.17.0", "v0.17.0^"):
                with self.assertRaises(ValueError):
                    tagged_source(value, Path(root))
