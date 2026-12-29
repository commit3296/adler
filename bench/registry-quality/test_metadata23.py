"""Local controls for the v0.23 review. No external fixtures or network."""
import unittest

import metadata23 as review


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.row = {"name": "Fixture", "rule_revision": "r", "upstream": None, "disposition": "default"}
        self.site = {"name": "Fixture", "tags": ["source:local"]}
        self.rows = {"id": (self.site, self.row)}
        self.trace = dict(first_commit="a", rules=[("a", "r")], rule_revision="r", changed_template=False,
                          upstream="sherlock", disposition="confirmed", citation_sha256="citation")

    def test_local_import_keeps_gap_and_blank(self):
        entry = review.origins(self.rows, {"id": self.trace})["id"]
        self.assertTrue(entry["tag_gap"])
        self.assertEqual(entry["ledger_change"], "deferred_pending_maintainer_review")
        self.assertIsNone(self.row["upstream"])

    def test_missing_and_stale_evidence(self):
        with self.assertRaisesRegex(ValueError, "cohort"):
            review.origins(self.rows, {"other": self.trace})
        for change in (dict(rule_revision="old"), dict(changed_template=True), dict(citation_sha256=None),
                       dict(upstream="wmn"), dict(rules=[("a", "r"), ("b", "s"), ("c", "r")])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                review.origins(self.rows, {"id": {**self.trace, **change}})

    def test_unresolved_remains_outside_accepted_batch(self):
        self.trace.update(disposition="unresolved", upstream=None)
        self.assertEqual(review.origins(self.rows, {"id": self.trace}), {})

    def test_dictionary_requires_an_explicit_unique_role(self):
        data = {"schema_version": 1, "roles": {role: [] for role in review.ROLES}}
        data["roles"]["unknown"].append("xx")
        self.assertEqual(review.dictionary(data, {"xx"}), {"xx": "unknown"})
        for tokens in ({"xy"}, {"xx", "xy"}, set()):
            with self.assertRaises(ValueError):
                review.dictionary(data, tokens)
        data["roles"]["topic"].append("xx")
        with self.assertRaises(ValueError):
            review.dictionary(data, {"xx"})

    def test_heuristic_and_topic_gaps_are_distinct(self):
        lookup = {"misc": "unknown", "source:local": "source", "xx": "ambiguous_code",
                  "region:yy": "geography", "art": "topic"}
        for tags, expected in [([], (1, 1, 1)), (["source:local"], (1, 1, 1)),
                               (["xx", "region:yy"], (0, 1, 1)), (["misc"], (0, 0, 1)),
                               (["misc", "art"], (0, 0, 0))]:
            self.site["tags"] = tags
            c = review.counts(self.rows, lookup)
            self.assertEqual((c["without_non_source"], c["heuristic_gap"], c["without_topic"]), expected)

    def test_code_history_and_no_auto_merge(self):
        self.row["upstream"] = "maigret"
        for tags, decision in [(["xx"], "defer_disjoint"), (["xx", "yy"], "retain_partial")]:
            self.site["tags"] = tags + ["region:yy"]
            initial = {"Fixture": {"tags": tags}}
            current = {"Fixture": self.site}
            entry = review.differences(self.rows, initial, current)["id"]
            self.assertEqual(entry["decision"], decision)
            self.assertEqual(self.site["tags"], tags + ["region:yy"])
            with self.assertRaises(ValueError):
                review.differences(self.rows, current, current)

    def test_curated_rank_does_not_confirm_origin(self):
        self.site["popularity"] = 1
        result = review.ranked(self.rows, {"Fixture": {"popularity": 1}}, {"id"})["id"]
        self.assertIsNone(result["source"])
        self.assertIsNone(result["last_independent_review"])
        self.assertTrue(result["local_import"])
        for rank in (True, 2):
            with self.assertRaises(ValueError):
                review.ranked(self.rows, {"Fixture": {"popularity": rank}}, {})

    def test_receipt_and_readme_are_both_checked(self):
        populations = {scope: dict(with_region=1, rows=10) for scope in ("raw", "default")}
        actual = {"stage05": {"populations": populations, "default_ranked": 3}}
        review.verify(actual, actual, "3 ranked entries. 1 of 10 raw and 1 of 10 default")
        with self.assertRaisesRegex(ValueError, "README"):
            review.verify(actual, actual, "3 ranked entries. 1 of 10 raw and 2 of 10 default")
        with self.assertRaisesRegex(ValueError, "receipts"):
            review.verify(actual, {}, "")
