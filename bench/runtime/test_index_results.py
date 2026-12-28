"""Validate trial coverage and reporting, never time a CI machine."""

import csv
import itertools
from pathlib import Path
import unittest


class IndexEvidence(unittest.TestCase):
    def test_paired_coverage(self):
        trial = Path(__file__).with_name("index")
        with (trial / "macos-arm64.csv").open(newline="") as f:
            results = list(csv.DictReader(f))
        expected = set(itertools.product(
            ("filter", "list", "get"), (1, 50, 200, 201, 500), (1, 32), (1, 2, 3)
        ))
        pairs = {}
        for item in results:
            operation = item["operation"]
            key = (operation, int(item["files"]), int(item["rows"]), int(item["pair"]))
            variants = pairs.setdefault(key, {})
            variant = item["variant"]
            self.assertNotIn(variant, variants)
            self.assertEqual(int(item["samples"]), 41)
            self.assertGreater(int(item["source_bytes"]), 0)
            self.assertGreater(int(item["peak_rss_bytes"]), 0)
            self.assertEqual(int(item["index_bytes"]) > 0, variant == "sqlite")
            self.assertGreaterEqual(int(item["p95_us"]), int(item["p50_us"]))
            variants[variant] = int(item["source_bytes"])
        self.assertEqual(set(pairs), expected)
        for key, sizes in pairs.items():
            self.assertEqual(set(sizes), {"sqlite", "json"}, key)
            self.assertEqual(sizes["sqlite"], sizes["json"], key)


if __name__ == "__main__":
    unittest.main()
