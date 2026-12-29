"""Stage 09 input tests. No model calls or output comparisons."""
from collections import Counter
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import parents22 as suite
from audit21_catalog import family
from fixtures08 import digest, encode


class DirectoryTests(unittest.TestCase):
    def test_regeneration_and_stale_input(self):
        self.assertEqual(suite.generate(), suite.load())
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "modified.json"
            data = suite.generate()
            data["parents"][0]["withheld"] = []
            path.write_text(suite.render(data), encoding="utf-8")
            with patch.object(suite, "MANIFEST", path), self.assertRaises(ValueError):
                suite.load()

    def test_distinct_directories(self):
        parents = suite.load()["parents"]
        self.assertEqual(len(parents), 40)
        for key in ("id", "template", "signals"):
            self.assertEqual(len({encode(p[key]) for p in parents}), 40)
        for p in parents:
            self.assertEqual(family(p["signals"]), p["family"])
            self.assertEqual(set(p["directory"]), set(suite.REFERENCES))
            self.assertEqual(set(p["directory"].values()), set(p["observations"]))
            self.assertEqual(len(p["observations"]), 3)
            host = urlsplit(p["template"]).hostname
            self.assertTrue(host.endswith(".invalid"))
            for reply in p["observations"].values():
                url = urlsplit(reply["final_url"])
                self.assertEqual((url.scheme, url.hostname), ("https", host))

    def test_primary_design(self):
        rows = suite.primary()
        self.assertEqual(len(rows), 120)
        for key in ("id", "fixture_sha256"):
            self.assertEqual(len({r[key] for r in rows}), 120)
        self.assertEqual(len({r["fixture"]["username"] for r in rows}), 120)
        for row in rows:
            fixture = row["fixture"]
            self.assertEqual(set(fixture), {"status", "body", "final_url", "username", "signals"})
            self.assertEqual(digest(encode(fixture)), row["fixture_sha256"])
        for group in product(suite.SPLITS, suite.FAMILIES):
            cases = [r for r in rows if (r["split"], r["family"]) == group]
            self.assertEqual(len({r["parent"] for r in cases}), 4)
            self.assertEqual(Counter((r["reference"], r["expected"]) for r in cases), {
                ("present", "found"): 3, ("absent", "not_found"): 3,
                ("present", "uncertain"): 1, ("absent", "uncertain"): 1,
                ("indeterminate", "uncertain"): 4,
            })

    def test_replacing_responses_preserves_truth_and_policy(self):
        data = suite.generate()
        original = suite.primary(data)
        for p in data["parents"]:
            for card in p["observations"].values():
                card.update(body="", status=503)
        changed = suite.primary(data)
        for left, right in zip(original, changed, strict=True):
            for key in ("id", "parent", "reference", "expected"):
                self.assertEqual(left[key], right[key])
            self.assertNotEqual(left["fixture_sha256"], right["fixture_sha256"])


if __name__ == "__main__":
    unittest.main()
