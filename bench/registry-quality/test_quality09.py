"""Aggregate contract and failure checks. No release or network access."""
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

import quality09 as q


class QualityReportTests(unittest.TestCase):
    def test_repeatable_aggregate(self):
        revision = "b" * 40
        data = q.build(revision, "preview")
        self.assertEqual(q.render(data), q.render(q.build(revision, "preview")))
        self.assertEqual(tuple(data["sections"]), q.SECTIONS)
        for key, section in data["sections"].items():
            with self.subTest(section=key):
                self.assertEqual(section["tag"], data["tag"])
                digest = section.pop("receipt")
                self.assertEqual(digest, sha256(q.compact(section)).hexdigest())
                for path, expected in section["sources"].items():
                    self.assertEqual(sha256((q.ROOT / path).read_bytes()).hexdigest(), expected)
                for metric in section["metrics"].values():
                    self.assertEqual(set(metric), {"label", "value", "unit"})
                    self.assertTrue(metric["value"] is None or type(metric["value"]) is int)
        self.assertIsNone(data["sections"]["outcomes"]["metrics"]["live_accuracy"]["value"])
        for field in ("username", "url", "case_id", "scan_id", "handle", "observations", "samples_ns"):
            self.assertNotIn('"' + field + '":', q.render(data).decode())

    def test_unexpected_detail_or_corrupt_totals_fail_closed(self):
        section = q.runtime()
        with self.assertRaises(ValueError):
            q.seal(dict(section, examples=["private"]))
        for value in (True, -1, 1.5, "private", 2**55):
            with self.subTest(value=value), self.assertRaises(ValueError):
                q.seal(dict(section, denominator=value))
        with self.assertRaises(ValueError):
            q.seal(dict(section, sources=["../outside.json"]))

    def test_stale_runtime_receipt(self):
        with patch.object(q.budget08, "compare", return_value={}):
            with self.assertRaisesRegex(ValueError, "assessment mismatch"):
                q.runtime()

    def test_incompatible_fixture(self):
        original = json.loads

        def changed(raw, *args, **kwargs):
            value = original(raw, *args, **kwargs)
            if isinstance(value, dict) and "response_sha256" in value and "method" not in value:
                value["fixture"]["fixture_sha256"] = "0" * 64
            return value

        with patch.object(q.json, "loads", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "fixture mismatch"):
                q.runtime()
