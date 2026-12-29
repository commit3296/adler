"""Negative controls for the stage 06 topic pilot."""
import unittest

import metadata23
import topics23
from provenance import revision


class TopicPilotTests(unittest.TestCase):
    def setUp(self):
        self.site = dict(name="Main", url="https://example.invalid/{username}")
        self.row = dict(id="primary", upstream=None, restricted=False, disposition="default",
                        rule_revision=revision(self.site, {}))
        self.gap = dict(rule_revision=self.row["rule_revision"], scope="remaining",
                        history_pair=None, history_name=None, history_template=None,
                        supplementary_match="none", supplementary_evidence={})
        self.roles = {"links": "topic", "misc": "unknown", "music": "topic"}
        self.duplicate = dict(self.site, name="Alias", tags=["links", "source:maigret"],
                              disabled=True, disabled_reason="duplicate of Main")
        self.ledger = dict(id="alias", canonical_id="primary", upstream="maigret",
                           disposition="disabled", restricted=False, rule_revision=revision(self.duplicate, {}))
        self.seed = {"Main": self.site, "Alias": dict(self.duplicate, disabled=False)}
        self.dedup = {"Main": self.site, "Alias": self.duplicate.copy()}

    def proposal(self):
        return topics23.alias_proposal((self.site, self.row), (self.duplicate, self.ledger),
                                       self.seed, self.dedup, self.roles, {})

    def decision(self, references=None, proposal=None):
        return topics23.classify((self.site, self.row), self.gap, references or {}, self.roles,
                                 [{}, {}], proposal)

    def test_pilot_is_closed_to_swaps_reordering_and_repeats(self):
        for keys in [[], ["id"] * 25, list(range(25)), list(reversed(range(25)))]:
            with self.assertRaisesRegex(ValueError, "pilot"):
                topics23.review(keys)

    def test_linked_duplicate_is_only_a_proposal(self):
        self.gap["history_template"] = metadata23.IMPORT
        result = self.decision(proposal=self.proposal())
        self.assertEqual(result["decision"], "defer")
        self.assertEqual(result["proposed_topics"], ["links"])
        self.assertIsNone(self.row["upstream"])
        self.assertNotIn("tags", self.site)
        with self.assertRaisesRegex(ValueError, "template"):
            self.decision()

    def test_broken_alias_chain_cannot_supply_a_proposal(self):
        for mapping, field, value in [(self.ledger, "canonical_id", "other"),
                                      (self.ledger, "restricted", True),
                                      (self.ledger, "rule_revision", "stale"),
                                      (self.ledger, "upstream", "wmn"),
                                      (self.dedup["Alias"], "disabled_reason", "other"),
                                      (self.seed["Alias"], "url", "https://other.invalid"),
                                      (self.seed["Alias"], "tags", ["music"]),
                                      (self.roles, "links", "unknown")]:
            old = mapping[field]
            mapping[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.proposal()
            mapping[field] = old

    def test_supplementary_topic_cannot_fill_even_identical_rules(self):
        for tag, count in [("misc", 0), ("music", 1)]:
            other = dict(self.site, tags=[tag])
            ledger = dict(winner_ids=["primary"], disposition="overlap_both",
                          rule_revision=revision(other, {}))
            self.gap.update(supplementary_match="both",
                            supplementary_evidence={"other": metadata23.sha([tag])})
            result = self.decision({"other": (other, ledger)})
            self.assertEqual(result["decision"], "defer")
            self.assertFalse(result["proposed_topics"])
            self.assertTrue(result["evidence"]["same_rule_without_tags"])
            self.assertEqual(result["evidence"]["supplementary_topic_count"], count)
            ledger["winner_ids"] = ["other"]
            with self.assertRaisesRegex(ValueError, "stale"):
                self.decision({"other": (other, ledger)})

    def test_missing_evidence_and_stale_binding(self):
        self.assertEqual(self.decision()["reason"], "no_local_topic_evidence")
        self.gap["supplementary_match"] = "name_only"
        with self.assertRaisesRegex(ValueError, "missing"):
            self.decision()
        self.gap["rule_revision"] = "expired"
        with self.assertRaisesRegex(ValueError, "stale"):
            self.decision()
