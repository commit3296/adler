"""Compatibility checks for the frozen saved projection cohort."""
import unittest

from projection07 import project


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = dict(username="fixture", site_count=1, created_at_ms=0,
                            outcomes=[dict(site="Local", url="https://example.invalid/fixture")])
        self.scope = dict(selected=1, completed=1, unresolved=0, cancelled=0,
                          unreturned=0, excluded=None, status="finished")
        self.report = dict(schema_version=6, revision="a"*64, username="fixture", execution=self.scope,
                           summary=dict(total=1, found=0, not_found=1, uncertain=0))

    def test_keeps_historical_outcome_and_original_document(self):
        self.assertEqual(project(self.report, self.fixture)["outcome"], "not_found")
        self.assertEqual(self.report["schema_version"], 6)
        self.assertEqual(self.report["execution"], self.scope)

    def test_invalid_context_cannot_enter_legacy_comparison(self):
        for field, value in [("schema_version", 5), ("revision", ""), ("undated", True)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                project(dict(self.report, **{field: value}), self.fixture)
        for field, value in [("selected", 100), ("unreturned", 1), ("status", "incomplete"),
                             ("completed", True), ("excluded", 1), ("cancelled", -1)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                project(dict(self.report, execution=dict(self.scope, **{field: value})), self.fixture)
