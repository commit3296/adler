"""No replay needed. Exercise the frozen roster before any predictions."""
from collections import Counter, defaultdict
from itertools import product
import unittest
from urllib.parse import urlsplit

import controls23 as suite
from fixtures08 import digest, encode


class ControlsTests(unittest.TestCase):
    def setUp(self):
        self.cases = suite.rows()
        self.dev = next(r for r in self.cases if r["split"] == "development")
        self.held = next(r for r in self.cases if r["split"] == "sealed")

    def test_exact_marginals_and_status_only_ceiling(self):
        receipt = suite.preflight(self.cases[::-1])
        self.assertEqual((receipt["cases"], receipt["parents"], receipt["families"]),
                         (144, 16, 4))
        self.assertEqual(receipt["splits"], {"development": 72, "sealed": 72})
        for split, n in receipt["splits"].items():
            rows = [r for r in self.cases if r["split"] == split]
            for field in suite.FIELDS:
                answers = defaultdict(Counter)
                for row in rows:
                    answers[encode(row["fixture"][field])][row["expected"]] += 1
                # Even a lookup table fitted on this very split gets at most 1/3.
                self.assertEqual(sum(max(c.values()) for c in answers.values()), n // 3)
            matrix = Counter((r["fixture"]["status"], r["expected"]) for r in rows)
            self.assertEqual(matrix, dict.fromkeys(product(
                (200, 202, 203), ("found", "not_found", "uncertain")), 8))

    def test_payload_boundary(self):
        for row in self.cases:
            fixture = row["fixture"]
            self.assertEqual(set(fixture), {"body", "signals", "username", "status", "final_url"})
            self.assertTrue(urlsplit(fixture["final_url"]).hostname.endswith(".invalid"))
            self.assertEqual(row["fixture_sha256"], digest(encode(fixture)))
        self.dev["fixture"]["expected"] = self.dev["expected"]
        self.rebind()
        with self.assertRaisesRegex(ValueError, "payload"):
            suite.preflight(self.cases)

    def rebind(self):
        self.dev["fixture_sha256"] = digest(encode(self.dev["fixture"]))

    def test_stale_then_rebound_shortcut(self):
        self.dev["fixture"]["status"] = 404
        with self.assertRaisesRegex(ValueError, "stale"):
            suite.preflight(self.cases)
        self.rebind()
        with self.assertRaisesRegex(ValueError, "single-field control: status"):
            suite.preflight(self.cases)

    def test_family_and_source_leakage(self):
        for key in ("parent", "family"):
            with self.subTest(key=key):
                one = dict(self.held, **{key: self.dev[key]})
                with self.assertRaisesRegex(ValueError, f"leakage: {key}"):
                    suite.preflight([one, self.dev])

    def test_near_duplicate_with_different_signals_host_and_user(self):
        held = self.held["fixture"]
        dev = self.dev["fixture"]
        dev["body"] = "\n " + held["body"].replace(held["username"], dev["username"])
        self.rebind()
        with self.assertRaisesRegex(ValueError, "leakage: template"):
            suite.preflight(self.cases)

    def test_prior_release_overlap(self):
        self.dev["fixture"]["username"] = suite.parents22.primary()[0]["fixture"]["username"]
        self.rebind()
        with self.assertRaisesRegex(ValueError, "leakage: username"):
            suite.preflight(self.cases)

    def test_duplicate_and_whole_missing_parent(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            suite.preflight(self.cases + [self.dev])
        with self.assertRaisesRegex(ValueError, "roster"):
            suite.preflight([r for r in self.cases if r["parent"] != self.dev["parent"]])

    def test_metadata_and_truth_binding(self):
        self.dev["id"] = digest("unbound")
        with self.assertRaisesRegex(ValueError, "roster"):
            suite.preflight(self.cases)
        self.dev["expected"] = "made_up"
        with self.assertRaisesRegex(ValueError, "reference"):
            suite.preflight(self.cases)


if __name__ == "__main__":
    unittest.main()
