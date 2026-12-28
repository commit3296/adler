"""Synthetic metadata only. No registry names, accounts or network calls."""

import json
import unittest

from merge_audit import audit, check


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
        supplement = [row("alpha", "other", tags=["nsfw"]), row("Beta", "a", tags=["source:x", "nsfw"]),
                      row("Alias", "a", disabled=True, disabled_reason="duplicate of Beta")]
        report = audit(base, supplement)
        self.assertEqual(report["enabled_lost_to_disabled_name"], 1)
        self.assertEqual(report["duplicate_references"], 2)
        self.assertEqual(report["listed"]["entries"], 0)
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

    def test_disabled_or_unknown_canonical_target_is_rejected(self):
        for target in ("missing", "disabled", ""):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, "duplicate"):
                audit([row("Disabled", "a", disabled=True),
                       row("Alias", "b", disabled=True, disabled_reason=f"Duplicate of {target}")], [])

    def test_restriction_follows_disabled_alias(self):
        base = [row("Alias", "a", disabled=True, disabled_reason="duplicate of Canonical"),
                row("Canonical", "b")]
        with self.assertRaisesRegex(ValueError, "restriction"):
            audit(base, [row("Alias", "c", tags=["nsfw"])])
        base[0]["tags"] = ["nsfw"]
        with self.assertRaisesRegex(ValueError, "restriction"):
            audit(base, [])

    def test_name_and_url_can_point_to_different_winners(self):
        base = [row("Alpha", "a", tags=["nsfw"]), row("Beta", "b")]
        report = audit(base, [row("ALPHA", "b", tags=["NSFW"])])
        self.assertEqual(report["restricted_lost_to_visible_base"]["same_template"], 1)
        with self.assertRaisesRegex(ValueError, "restricted"):
            check(report, report["review"])

    def test_review_pins_membership_even_if_loader_and_model_agree(self):
        before = audit([row("A", "a"), row("B", "b", tags=["nsfw"])], [])
        after = audit([row("B", "b"), row("A", "a", tags=["nsfw"])], [], ["B"])
        check(before, before["review"])
        with self.assertRaisesRegex(ValueError, "review"):
            check(after, before["review"])

    def test_disabled_winner_decision_cannot_change_silently(self):
        base = [row("Reserved", "a", disabled=True, disabled_reason="Honest Limits: fixture")]
        reviewed = audit(base, [row("reserved", "b")])["review"]
        with self.assertRaisesRegex(ValueError, "review"):
            check(audit(base, [row("reserved", "c")]), reviewed)

    def test_opt_in_and_base_membership_are_checked(self):
        base = [row("A", "a"), row("B", "b", tags=["nsfw"])]
        for args in ({"base_names": ["B"]}, {"enabled_names": ["A", "A"]}):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "listing"):
                audit(base, [], **args)
