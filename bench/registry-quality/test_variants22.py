"""Static checks only. No comparison adapter or scoring is involved."""
import unittest
from collections import Counter

import parents22
import variants22
from cohort06 import sha256


class SavedVariants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.primaries = parents22.primary(parents22.generate())

    def test_identity_support_and_fingerprints(self):
        sources = {row["id"]: row for row in self.primaries}
        batches = variants22.build(self.primaries)
        seen = set(sources)
        for name, count in (("saved", 9), ("accounting", 1)):
            rows = batches[name]
            self.assertEqual(Counter(r["primary_id"] for r in rows), dict.fromkeys(sources, count))
            self.assertEqual(len({r["fixture_sha256"] for r in rows}), 120 * count)
            for row in rows:
                source = sources[row["primary_id"]]
                self.assertNotIn(row["id"], seen)
                seen.add(row["id"])
                for key in ("parent", "family", "split", "reference"):
                    self.assertEqual(row[key], source[key])
                self.assertEqual(row["fixture_sha256"], sha256(row["fixture"]))

    def test_reject_duplicate_primary_and_cross_split_parent(self):
        a, b = self.primaries[:2]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            variants22.build([a, a])
        with self.assertRaisesRegex(ValueError, "spans splits"):
            variants22.build([a, dict(b, parent=a["parent"], split="other")])

    def test_saved_policy_and_order(self):
        for source in self.primaries:
            cases = {r["variant"]: r for r in variants22.build([source])["saved"]}
            clean = source["expected"]
            reason = "inconclusive_evidence" if clean == "uncertain" else None
            conflict = ("uncertain", "invalid_saved_outcome", "conflict")
            invalid = ("uncertain", "invalid_saved_outcome", "invalid_reason")
            self.assertEqual({k: (r["expected"], r["expected_reason"], r["expected_issue"])
                              for k, r in cases.items()}, {
                "intact": (clean, reason, None), "duplicate": (clean, reason, "duplicate"),
                "conflict": conflict, "conflict_reversed": conflict,
                "found_with_reason": invalid, "not_found_with_reason": invalid,
                "explicit_uncertainty": ("uncertain", "deadline", None),
                "missing_reason": invalid, "missing_row": (None, None, None),
            })
            rows = {k: c["fixture"]["outcomes"] for k, c in cases.items()}
            self.assertEqual(rows["duplicate"], rows["intact"] * 2)
            self.assertEqual([r["kind"] for r in rows["conflict"]], ["found", "not_found"])
            self.assertEqual(rows["conflict_reversed"], rows["conflict"][::-1])
            for row in rows["conflict"]:
                self.assertNotIn("reason", row)
                self.assertEqual(rows[row["kind"] + "_with_reason"], [dict(row, reason="deadline")])
            self.assertNotIn("reason", rows["missing_reason"][0])
            self.assertEqual(rows["explicit_uncertainty"], [dict(rows["missing_reason"][0],
                                                                 reason="deadline")])

    def test_empty_reply_is_returned_and_dropped_reply_is_missing(self):
        batches = variants22.build(self.primaries[:1])
        cases = {r["variant"]: r for r in batches["saved"]}
        self.assertEqual(cases["missing_row"]["fixture"]["outcomes"], [])
        self.assertTrue(all(r["expected_state"] == "returned" for r in cases.values()))
        dropped, = batches["accounting"]
        self.assertEqual(dropped["expected_state"], "missing")
        self.assertIsNone(dropped["expected"])
        self.assertEqual(dropped["fixture"], dict(drop_reply_for=cases["intact"]["id"],
                                                  source_sha256=cases["intact"]["fixture_sha256"]))


if __name__ == "__main__":
    unittest.main()
