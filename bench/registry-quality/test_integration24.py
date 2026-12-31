import unittest

from integration24 import OUT, read_json, verify
import policy23
from regression24 import grouped


class IntegrationTest(unittest.TestCase):
    def test_compatible_reader(self):
        reference = read_json(OUT / "reference.json")["examples"]["base"][0]["response"]
        verify(reference, dict(reference, extra=None))
        for key, value in (("schema_version", 3), ("catalog", "combined"),
                           ("policy_blocked", -1), ("top", 0), ("above_top", False)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify(reference, {**reference, key: value})
        for key in reference:
            with self.subTest(missing=key), self.assertRaises(ValueError):
                verify(reference, {k:v for k,v in reference.items() if k != key})

    def test_permutations_preserve_multiplicity_and_labels(self):
        policy, votes = policy23._frozen()
        for ordered, expected in [(True, (10, 2, 8, 7)), (False, (9, 3, 6, 6))]:
            view = grouped(policy["inputs"], votes, ordered)
            self.assertEqual((view["groups"], len(view["conflicts"]), view["scored"], view["matched"]),
                             expected)
        self.assertIn(["absent-03", "present-04"], view["conflicts"])
        row = next(r for r in votes if r["id"] == "present-04")
        row["candidate"]["outcome"] = "found"
        with self.assertRaisesRegex(ValueError, "permutation"):
            grouped(policy["inputs"], votes, False)
