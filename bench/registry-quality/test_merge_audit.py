"""Synthetic metadata only. No registry names, accounts or network calls."""

import json
import unittest

from merge_audit import audit


def row(name, path, **fields):
    return {"name": name, "url": "https://example.invalid/" + path, **fields}


class MergeAuditTests(unittest.TestCase):
    def test_collision_partition_and_visibility(self):
        base = [row("Alpha", "a"), row("Beta", "b"), row("Gamma", "c")]
        supplement = [row("alpha", "a", tags=["NSFW"]), row("BETA", "other", tags=["nsfw"]),
                      row("Delta", "c", tags=["nsfw"]), row("New", "d", tags=["nsfw"])]
        report = audit(base, supplement)
        self.assertEqual(report["overlaps"], {"name_only": 1, "url_only": 1, "both": 1})
        self.assertEqual(report["restricted_lost_to_visible_base"],
                         {"same_template": 2, "different_template": 1})
        self.assertEqual(report["enabled"]["entries"], 4)
        self.assertEqual(report["listed"]["entries"], 3)
        self.assertNotIn("Alpha", json.dumps(report))
        self.assertNotIn("example.invalid", json.dumps(report))

    def test_disabled_names_are_reserved_but_urls_are_not(self):
        base = [row("Alpha", "a", disabled=True, disabled_reason="duplicate of Beta")]
        supplement = [row("alpha", "other", tags=["nsfw"]), row("Beta", "a", tags=["source:x"]),
                      row("Alias", "a", disabled=True, disabled_reason="duplicate of missing")]
        report = audit(base, supplement)
        self.assertEqual(report["enabled_lost_to_disabled_name"], 1)
        self.assertEqual(report["duplicate_references"], 2)
        self.assertEqual(report["unresolved_duplicate_references"], 1)
        self.assertEqual(report["listed"]["source_tags_only"], 1)
        self.assertEqual(report["merged"], 3)
        self.assertEqual(sum(report["restricted_lost_to_visible_base"].values()), 0)

    def test_ambiguous_names_in_one_input(self):
        with self.assertRaises(ValueError):
            audit([row("Alpha", "a"), row("ALPHA", "b")], [])

    def test_loader_parity_requires_the_same_rows_even_with_equal_totals(self):
        base = [row("Alpha", "a"), row("Beta", "b")]
        audit(base, [], listed_names=["Beta", "Alpha"])
        with self.assertRaises(ValueError):
            audit(base, [], listed_names=["Alpha", "Alpha"])
