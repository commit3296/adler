"""Policy gate regression tests using only local ledgers and synthetic mutations."""
from copy import deepcopy
import unittest
from unittest.mock import patch

import policy22
from merge_audit import read_json
from review21 import inputs


class PolicyReview(unittest.TestCase):
    def setUp(self):
        self.entries, self.http = inputs()
        self.expected = policy22.read_json(policy22.RECEIPT)
        # Only exceptional states generate decisions. CI checks all states natively.
        self.exceptions = self.expected["exceptions"]
        self.states = {k: self.exceptions.get(k, {}).get("state", "none") for k in self.entries}

    def check(self):
        return policy22.review(self.entries, self.http, self.states)

    def test_union_excludes_the_example_conflict(self):
        data = self.check()
        unsupported = {k for k, v in self.states.items() if v == "unsupported"}
        conflict, = (k for k, v in self.states.items() if v == "conflict")
        self.assertEqual(len(unsupported), 8)
        self.assertEqual(len(unsupported & self.http), 1)
        self.assertTrue(unsupported <= data["blocked"])
        self.assertNotIn(conflict, data["blocked"])
        self.assertEqual(len(data["blocked"]), 645)
        self.assertEqual(data["totals"]["eligible_ceiling"], 1560)
        self.assertEqual(data["exceptions"][conflict]["actions"],
                         ["withhold_example_pending_manual_review"])

    def test_every_shadow_is_an_overlap_and_alternate_winners_are_retained(self):
        result = self.check()
        self.assertEqual(result["totals"]["overlaps"], 264)
        self.assertEqual(len(result["shadows"]), 11)
        self.assertTrue(result["blocked"].isdisjoint(result["shadows"]))
        self.assertEqual(sum(len(r["winners"]) == 2 for r in result["shadows"].values()), 5)
        for key, pair in result["shadows"].items():
            self.assertEqual(set(pair["winners"]), set(self.entries[key]["winner_ids"]))
            self.assertEqual(self.entries[pair["disabled_id"]]["disposition"], "disabled")

    def test_disabled_supplement_is_not_counted_as_a_shadow(self):
        disabled = policy22.disabled_inputs()
        pairs = policy22.shadows(self.entries, disabled)
        key = next(iter(pairs))
        self.assertEqual(set(policy22.shadows(self.entries, disabled | {key})), set(pairs) - {key})

    def test_equal_count_policy_transfer_fails(self):
        key = next(k for k in self.exceptions if k not in self.http)
        other = next(k for k, row in self.entries.items() if k not in self.http
                     and k not in self.exceptions and row["disposition"] == "default")
        self.states[key], self.states[other] = self.states[other], self.states[key]
        with self.assertRaisesRegex(ValueError, "policy or rule changed"):
            self.check()

    def test_missing_owner_or_changed_action_fails(self):
        for field in ("owner", "actions"):
            changed = deepcopy(self.expected)
            del changed["exceptions"][next(iter(self.exceptions))][field]

            def modified(path):
                return changed if path == policy22.RECEIPT else read_json(path)

            with self.subTest(field=field), patch.object(policy22, "read_json", modified):
                with self.assertRaisesRegex(ValueError, "review changed"):
                    self.check()

    def test_shadow_winner_loss_canonical_and_restriction_drift_fail(self):
        key, pair = next((k, p) for k, p in self.expected["shadows"].items() if len(p["winners"]) == 2)
        winner = pair["disabled_id"]
        for target, field, value in [(key, "winner_ids", [winner]), (key, "winner_ids", []),
                                     (winner, "canonical_id", None),
                                     (key, "restricted", not pair["restricted"])]:
            with self.subTest(target=target, field=field), patch.dict(self.entries[target], {field: value}):
                with self.assertRaisesRegex(ValueError, "review changed|lost a reviewed overlap"):
                    self.check()
