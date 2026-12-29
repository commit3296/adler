"""Fail closed on stale decisions and distinguish partial repairs from closed IDs."""
import copy
import unittest

import pilot23 as p


class PilotAccounting(unittest.TestCase):
    def test_queue_partition(self):
        result = p.batches(set("abcd"), set("bacx"), set("bdy"))
        self.assertEqual(result, {"dual": ["b"], "origin_only": ["a", "c"], "tag_only": ["d"]})

    def test_partial_and_reopened_ids(self):
        keys = set("abcd")
        previous = p.states(keys, set("ab"), {"a"})
        current = p.states(keys, {"d"}, set("ac"))
        result = p.delta(previous, current, approved={"a": {"origin"}, "b": {"origin"}},
                         previously_closed={"c"})
        self.assertEqual(result, dict(before=2, after=3, partial=1, closed=1, new=1,
                                      reopened=1, net_closures=-1, improved=False))

    def test_reject_exits_unapproved_and_unapplied_corrections(self):
        old = {"a": {"origin"}}
        for after, approvals in [({}, {}), ({"b": set()}, {}), ({"a": set()}, {}),
                                 (old, {"a": {"origin"}}), (old, {"b": {"tag"}})]:
            with self.assertRaises(ValueError):
                p.delta(old, after, approved=approvals, previously_closed=set())

    def test_real_review_receipt_has_no_complete_closures(self):
        receipt = p.read_json(p.RECEIPT)
        for scope, size in [("ceiling", 489), ("outside", 177)]:
            after = receipt["after"][scope]
            ids = [key for group in after["remaining"].values() for key in group]
            self.assertEqual(len(ids), size)
            self.assertEqual(len(set(ids)), size)
            self.assertEqual(after["delta"]["net_closures"], 0)
            self.assertFalse(after["delta"]["improved"])
        self.assertEqual(receipt["after"]["ceiling"]["delta"]["partial"], 25)
        self.assertEqual(receipt["shipped_unknown"]["default"], {"before": 304, "after": 279})

    def test_second_review_must_match_the_same_rule_and_decision(self):
        keys = [f"id{k:02}" for k in range(p.PILOT_SIZE)]
        revisions = dict.fromkeys(keys, "r")
        source = dict(rule_revision="r", decision="defer", reason="bundle_only",
                      evidence=dict(initial_revision="r"))
        topic = dict(rule_revision="r", decision="defer", reason="unknown", proposed_topics=[],
                     evidence=dict(supplementary_match="none"))
        other = dict(rule_revision="r", origin="confirm", topic="defer", supplementary="none",
                     reason="initial_reproduction_and_continuous_rule_without_bound_topic")
        second = {k: other.copy() for k in keys}

        def check(rows, overlay):
            return p.reconcile(keys, revisions, dict.fromkeys(keys, source),
                               dict.fromkeys(keys, topic), rows, overlay)

        self.assertEqual(len(check(second, revisions)), 25)
        for field, value in [("origin", "defer"), ("topic", "approve"), ("rule_revision", "bad"),
                             ("supplementary", "both"), ("reason", "secondary_only")]:
            changed = copy.deepcopy(second)
            changed[keys[0]][field] = value
            with self.assertRaises(ValueError):
                check(changed, revisions)
        for overlay in [{}, dict(revisions, id00="changed"), dict(revisions, extra="r")]:
            with self.assertRaises(ValueError):
                check(second, overlay)
