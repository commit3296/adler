"""Check the interface between the Rust test runner and the report generator."""
import json
from pathlib import Path
import tempfile
import unittest

from snapshot import parse_counts, tagged_source, COUNTS


class SnapshotTests(unittest.TestCase):
    def test_output(self):
        counts = dict.fromkeys(COUNTS, 2)
        line = "QUALITY_JSON=" + json.dumps(dict(counts, total=12))
        self.assertEqual(parse_counts(f"running 1 test\n{line}\n.\n"), counts)
        for output in ("", line + "\n" + line, "QUALITY_JSON={}",
                       "QUALITY_JSON=" + json.dumps(dict(counts, tp=True))):
            with self.assertRaises(ValueError):
                parse_counts(output)

    def test_only_release_tags(self):
        with tempfile.TemporaryDirectory() as root:
            for value in ("main", "--all", "../v0.17.0", "v0.17.0^"):
                with self.assertRaises(ValueError):
                    tagged_source(value, Path(root))
