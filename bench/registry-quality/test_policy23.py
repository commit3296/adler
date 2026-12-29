"""Exercise the v0.23 candidate gate without changing any historical receipts."""
import unittest
from unittest.mock import patch

import policy23


class CandidatePolicyTests(unittest.TestCase):
    def setUp(self):
        self.policy, self.votes = policy23._frozen()
        self.rows = {row["id"]: row for row in self.votes}

    def change(self, key, outcome):
        self.rows[key]["candidate"]["outcome"] = outcome

    def test_historical_controls(self):
        result = policy23.check()
        self.assertEqual(result["archived"], dict(groups=10, ambiguous=2, scored=8,
                                                 gains=0, losses=0, changes={}, violations=[]))
        self.assertEqual(result["archived"], policy23.evaluate(self.votes[::-1]))

    def test_labels_cannot_force_a_definite_target_for_an_ambiguous_array(self):
        for key in ("present-01", "present-06"):
            with self.subTest(key=key):
                policy, votes = policy23._frozen()
                policy["targets"][key] = "found"
                with self.assertRaisesRegex(ValueError, "contradictory"):
                    policy23._groups(policy, votes)

    def test_contract_and_output_integrity(self):
        for field, value in (("parent", "absent-04"), ("reference", "present"),
                             ("expected", "found"), ("baseline", self.rows["absent-01"]["baseline"]),
                             ("candidate", {"state": "missing", "outcome": None}),
                             ("candidate", {"state": "returned", "outcome": None}),
                             ("candidate", {"state": "returned", "outcome": "other"})):
            with self.subTest(field=field, value=value):
                with patch.dict(self.rows["absent-04"], {field: value}):
                    self.assertTrue(policy23.evaluate(self.votes)["violations"])
        for votes in (self.votes[:-1], self.votes + self.votes[:1]):
            self.assertTrue(policy23.evaluate(votes)["violations"])

    def test_every_changed_group_requires_its_own_review(self):
        self.change("present-04", "found")
        correction = policy23.evaluate(self.votes)
        self.assertTrue(correction["violations"])
        digest = correction["changes"]["present-04"]
        self.assertFalse(policy23.evaluate(self.votes, [digest])["violations"])
        for key in ("present-01", "absent-04"):
            self.change(key, "uncertain")
        pending = policy23.evaluate(self.votes, [digest])
        self.assertTrue(pending["violations"])
        second = pending["changes"]["present-01"]
        self.assertNotEqual(second, digest)
        for invalid in ([second], [digest, digest], [digest, second, second], [digest, "stale"]):
            self.assertTrue(policy23.evaluate(self.votes, invalid)["violations"])
        passed = policy23.evaluate(self.votes[::-1], [second, digest])
        self.assertFalse(passed["violations"])
        self.assertEqual(passed["gains"], 1)  # neither conflicting label adds support
        self.assertEqual(passed["scored"], 8)

    def test_review_cannot_override_a_regression(self):
        for key, outcome in (("present-02", "uncertain"), ("present-04", "uncertain"),
                             ("absent-05", "not_found"), ("absent-04", "not_found")):
            with self.subTest(key=key):
                with patch.dict(self.rows[key]["candidate"], outcome=outcome):
                    changes = policy23.evaluate(self.votes)["changes"]
                    self.assertTrue(policy23.evaluate(self.votes, changes.values())["violations"])

    def test_matching_definite_outputs_cannot_exploit_ambiguity(self):
        for key in ("present-06", "absent-06"):
            self.change(key, "found")
        changes = policy23.evaluate(self.votes)["changes"]
        result = policy23.evaluate(self.votes, changes.values())
        self.assertTrue(result["violations"])
        self.assertEqual(result["gains"], 0)

    def test_stale_bindings(self):
        for path in ("POLICY", "PAIRS", "SUITE"):
            wrong = policy23.PAIRS if path == "POLICY" else policy23.POLICY
            with self.subTest(path=path), patch.object(policy23, path, wrong):
                with self.assertRaises(ValueError):
                    policy23.evaluate(self.votes)
