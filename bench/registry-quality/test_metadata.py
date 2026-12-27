"""Aggregate-only fixtures. No registry edits, network, or production account data."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import metadata


class MetadataTests(unittest.TestCase):
    def test_source_tags_are_exclusive_and_mirrors_are_not_attribution(self):
        counts = metadata.summarize({"sites": [
            {"source": "private", "tags": ["source:"]},
            {"tags": ["source:wmn", "source:wmn"]},
            {"tags": ["source:maigret", "source:wmn"]},
            {"tags": ["source:private"]},
            {"tags": ["source:sherlock"]},
            {},
        ]})
        self.assertEqual(counts["source_tag_missing"], 2)
        self.assertEqual(counts["tags_missing"], 1)
        self.assertEqual(counts["source_tag_multiple"], 1)
        self.assertEqual(counts["source_wmn"], 1)
        self.assertEqual(counts["source_sherlock"], 1)
        self.assertEqual(counts["source_maigret"], 0)
        self.assertEqual(counts["source_other"], 1)
        self.assertNotIn("private", json.dumps(counts))

    def test_distinguishes_examples_without_claiming_they_are_verified(self):
        values = ["blue", ["blue", "blue"], ["blue", "x"], "x", " ", [], [""]]
        counts = metadata.summarize({"sites": [{"known_present": v} for v in values] + [{}]})
        self.assertEqual(counts["known_present_blue_only"], 2)
        self.assertEqual(counts["known_present_blue_with_others"], 1)
        self.assertEqual(counts["known_present_other"], 1)
        self.assertEqual(counts["known_present_missing"], 4)
        self.assertEqual(counts["freshness_unknown"], 8)

    def test_reasons_count_disabled_entries_only(self):
        reasons = [" ", "duplicate of Example", "Honest Limits: retired", "misc"]
        rows = [{"disabled": True, "disabled_reason": r} for r in reasons]
        counts = metadata.summarize({"sites": rows + [{"disabled_reason": "duplicate of Example"}]})
        self.assertEqual(counts["disabled"], 4)
        for key in ("disabled_duplicate", "disabled_honest_limits", "disabled_other",
                    "disabled_reason_missing", "enabled_with_reason"):
            self.assertEqual(counts[key], 1)

    def test_cli_counts_both_inputs_before_merge_and_never_prints_rows(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            command = [sys.executable, metadata.__file__, "--data-dir", directory]
            for file in metadata.FILES:
                fixture = {"sites": [{"name": "private", "known_present": "private"}]}
                (root / file).write_text(json.dumps(fixture), encoding="utf-8")
            output = subprocess.check_output(command, text=True)
            self.assertNotIn("private", output)
            data = json.loads(output)
            self.assertEqual(data["totals"]["entries"], 2)
            for key, total in data["totals"].items():
                self.assertEqual(total, sum(row[key] for row in data["files"].values()))
            (root / metadata.FILES[1]).unlink()
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")

    def test_rejects_incomplete_or_malformed_snapshots(self):
        for bad in [{}, {"sites": []}, {"sites": [None]}, {"sites": [{"disabled": "false"}]},
                    {"sites": [{"tags": "one"}]}, {"sites": [{"known_present": 1}]}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                metadata.summarize(bad)


if __name__ == "__main__":
    unittest.main()
