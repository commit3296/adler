"""Local, synthetic controls for tag gaps. No live services or Git fixtures."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from tags22 import classify, summary, verified_rows


def pair(name, template, tags=(), scope="default"):
    site = dict(name=name, url=template, tags=list(tags))
    entry = dict(disposition=scope, rule_revision="revision",
                 upstream=next((t[7:] for t in tags if t.startswith("source:")), None))
    return site, entry


class TagReview(unittest.TestCase):
    def setUp(self):
        self.base = {
            "A": pair("Alpha", "local-a"),
            "B": pair("Beta", "local-b", ["source:import"]),
            "C": pair("Gamma", "local-c", scope="disabled"),
            "D": pair("Delta", "local-d", ["operational"]),
            "E": pair("Epsilon", "local-e", ["source:import", "category"]),
        }
        self.policy = {
            "A": ["revision", "default", "withhold_example_pending_manual_review"],
            "B": ["revision", "default", "block_plaintext", "quarantine_constraint"],
            "C": ["revision", "disabled", "block_plaintext"],
        }

    def test_disjoint_cohorts_and_overlap_preserve_policy(self):
        rows = classify(self.base, {}, self.policy, [])
        self.assertEqual(list(rows), ["A", "B", "C"])
        self.assertEqual([r["scope"] for r in rows.values()], ["remaining", "blocked", "disabled"])
        result = summary(rows)
        self.assertEqual(result["groups"], {"untagged": 2, "source_only": 1})
        self.assertEqual(result["attribution_overlap"], 2)
        for scope in result["batches"].values():
            for batch in scope.values():
                self.assertEqual(batch["before"], batch["after"])
        self.assertNotIn("Alpha", json.dumps(result))
        self.assertNotIn("local-b", json.dumps(result))

    def test_no_category_transfer_from_exact_partial_or_split_matches(self):
        supplemental = {
            "W1": pair("ALPHA", "local-a", ["red"]),
            "W2": pair("Beta", "local-c", ["green"]),
            "W3": pair("Other", "local-b", ["blue"]),
        }
        before = deepcopy((self.base, supplemental))
        rows = classify(self.base, supplemental, self.policy, [])
        self.assertEqual((self.base, supplemental), before)
        self.assertEqual([r["supplementary_match"] for r in rows.values()],
                         ["both", "split", "template_only"])
        self.assertTrue(all(r["disposition"] == "unresolved" for r in rows.values()))
        self.assertFalse(any("blue" in json.dumps(r) for r in rows.values()))
        self.assertEqual(set(rows["B"]["supplementary_evidence"]), {"W2", "W3"})

    def test_first_tagged_snapshot_never_transfers_by_template_or_name(self):
        snapshots = [
            ("a", {"sites": [pair("Alpha", "local-a", ["source:initial"])[0]]}),
            ("b", {"sites": [pair("Another", "local-a", ["red"])[0],
                             pair("Beta", "local-other", ["blue"])[0]]}),
            ("c", {"sites": [pair("Gamma", "local-c", ["green"])[0]]}),
        ]
        rows = classify(self.base, {}, self.policy, snapshots)
        self.assertEqual(rows["A"]["history_template"], "b")
        self.assertIsNone(rows["A"]["history_name"])
        self.assertEqual(rows["B"]["history_name"], "b")
        self.assertIsNone(rows["B"]["history_pair"])
        self.assertEqual(rows["C"]["history_pair"], "c")
        self.assertTrue(all(r["disposition"] == "unresolved" for r in rows.values()))

    def test_no_silent_new_gap_scope_or_stale_binding(self):
        with self.assertRaisesRegex(ValueError, "supplementary"):
            classify(self.base, {"W": pair("Other", "other")}, self.policy, [])
        with self.assertRaisesRegex(ValueError, "policy"):
            classify(self.base, {}, {"B": ["old", "default", "block_plaintext"]}, [])
        with self.assertRaisesRegex(ValueError, "membership"):
            classify({"F": pair("Another", "other", scope="restricted")}, {}, {}, [])
        self.base["B"][1]["upstream"] = None
        with self.assertRaisesRegex(ValueError, "attribution"):
            classify(self.base, {}, self.policy, [])

    def test_equal_totals_never_hide_reassigned_ids_or_changed_evidence(self):
        rows = classify(self.base, {"W": pair("ALPHA", "local-a", ["red"])}, self.policy, [])
        with patch("tags22.read_json", return_value=summary(rows)):
            with patch("tags22.review", return_value=dict(reversed(rows.items()))):
                self.assertEqual(verified_rows(), rows)
            for mutation in ("replacement", "link", "evidence"):
                altered = deepcopy(rows)
                if mutation == "replacement":
                    altered["X"] = altered.pop("A")
                elif mutation == "link":
                    altered["C"]["canonical_id"] = "A"
                else:
                    altered["A"]["supplementary_evidence"]["W"] = "changed"
                with self.subTest(mutation=mutation), patch("tags22.review", return_value=altered):
                    with self.assertRaisesRegex(ValueError, "membership or evidence"):
                        verified_rows()
