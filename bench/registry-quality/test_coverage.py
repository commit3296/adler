"""Keep the public coverage table reproducible from the bundled JSON files."""

import unittest

from merge_audit import DATA, FILES, audit, coverage_table, read_json


class CoverageTests(unittest.TestCase):
    def test_current_registry_documentation(self):
        report = audit(*(read_json(DATA / filename)["sites"] for filename in FILES))
        document = DATA.parents[1] / "docs/v0.19.0-registry.md"
        self.assertIn(coverage_table(report), document.read_text(encoding="utf-8"),
                      "Update the current table with merge_audit.py --table")

    def test_cohorts_preserve_missing_values_and_rank_ties(self):
        base = [
            dict(name="A", url="a", source="B", popularity=3),
            dict(name="B", url="b", tags=["source:x", "source:y"], popularity=3),
            dict(name="C", url="c", tags=["nsfw"], popularity=4),
            dict(name="D", url="d", disabled=True, disabled_reason="retired"),
        ]
        extra = [dict(name="a", url="duplicate", tags=["source:maigret"]),
                 dict(name="E", url="e", known_present="blue")]
        report = audit(base, extra)
        for key, size in (("raw", 6), ("enabled", 4), ("listed", 3)):
            row = report[key]
            self.assertEqual(row["entries"], size)
            self.assertEqual(row["freshness_unknown"], size)
            self.assertEqual(row["ranked"] + row["unranked"], size)
            self.assertEqual(row["shared_rank_entries"], 2)
        listed = report["listed"]
        self.assertEqual(listed["source_tag_missing"], 2)
        self.assertEqual(listed["mirror_reference"], 1)
        self.assertEqual(listed["source_tag_multiple"], 1)
        self.assertEqual(listed["distinct_ranks"], 1)
        self.assertEqual(report["raw"]["source_maigret"], 1)
        self.assertEqual(listed["source_maigret"], 0)
        self.assertIn("2 (66.7%)", coverage_table(report))
