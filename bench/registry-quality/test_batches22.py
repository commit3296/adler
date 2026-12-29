"""Synthetic controls for review joins and CLI selection."""
from subprocess import CompletedProcess
import unittest

from batches22 import reconcile
from filters22 import selections, verify_listing


class Worklists(unittest.TestCase):
    def setUp(self):
        self.records = {
            "base-a": (dict(upstream=None, disposition="default", rule_revision="a"), set()),
            "base-b": (dict(upstream="other", disposition="default", rule_revision="b"), {"source:other"}),
        }
        self.lineage = {"base-a": dict(rule_revision="a", changed_template=False, first_commit="12345678",
                                      batch="1234567", disposition="confirmed", upstream="sherlock")}
        self.categories = {
            "base-a": dict(scope="remaining", group="untagged", disposition="unresolved", upstream=None,
                           canonical_id=None, rule_revision="a"),
            "base-b": dict(scope="blocked", group="source_only", disposition="unresolved", upstream="other",
                           canonical_id=None, rule_revision="b"),
        }

    def run_review(self):
        return reconcile(self.records, self.lineage, self.categories, {"base-b"})

    def test_confirmed_import_never_supplies_a_category(self):
        result = self.run_review()
        self.assertEqual(result["unique_ids"], 2)
        self.assertEqual(result["both"], 1)
        self.assertEqual(result["lineage"]["1234567"]["after"], 0)
        self.assertEqual(result["categories"]["remaining_untagged"]["after"], 1)
        self.assertEqual(result["raw_missing_upstream"], 1)

    def test_reject_equal_count_substitution(self):
        for roster in [self.categories, self.lineage]:
            roster["other"] = roster.pop("base-a")
            with self.assertRaisesRegex(ValueError, "worklist IDs"):
                self.run_review()
            roster["base-a"] = roster.pop("other")

    def test_reject_changed_binding_or_unjustified_label(self):
        for row, changes in [
            (self.categories["base-a"], dict(scope="blocked", group="source_only", disposition="confirmed",
                                             canonical_id="base-b", rule_revision="b")),
            (self.lineage["base-a"], dict(batch="other", rule_revision="b", disposition="unresolved",
                                          upstream="other")),
        ]:
            for field, change in changes.items():
                with self.subTest(field=field):
                    old, row[field] = row[field], change
                    with self.assertRaises(ValueError):
                        self.run_review()
                    row[field] = old

    def test_tag_opt_in_and_exclusion(self):
        self.records["wmn-c"] = (dict(disposition="restricted"), {"nsfw", "source:other"})
        self.records["base-d"] = (dict(disposition="disabled"), {"source:other"})
        cases = dict(selections(self.records))
        self.assertEqual(cases[("--tag", "source:other")], {"base-b"})
        self.assertEqual(cases[("--exclude-tag", "source:other")], {"base-a"})
        self.assertEqual(cases[("--tag", "nsfw")], {"wmn-c"})
        self.assertEqual(cases[("--nsfw",)], {"base-a", "base-b", "wmn-c"})

    def test_empty_output_requires_filter_diagnostic_and_duplicate_names_fail(self):
        verify_listing(CompletedProcess([], 2, "", "no enabled sites match the filter"), [])
        with self.assertRaises(ValueError):
            verify_listing(CompletedProcess([], 2, "", "invalid argument"), [])
        with self.assertRaises(ValueError):
            verify_listing(CompletedProcess([], 0, "A\nA\n", ""), ["A", "B"])
