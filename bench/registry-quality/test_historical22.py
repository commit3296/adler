"""Regression controls for the two historical stage 10 suites."""
import copy
import json
import unittest

from compare import ROOT
import historical22 as history
from snapshot import digest


class HistoricalTests(unittest.TestCase):
    def setUp(self):
        self.contract = history.vote_contract()
        self.votes = self.contract["synthetic"], self.contract["cases"]
        # The alpha receipt supplies only the test shape for synthetic mutations.
        path = ROOT / "docs/evidence/v0.21.0/alpha/invariants.json"
        self.receipt = dict(json.loads(path.read_bytes()), version="adler 0.21.0")

    def test_measurement_inputs(self):
        for path, expected in {history.SUITE: self.contract["suite_sha256"], **history.LOCKS}.items():
            with self.subTest(path=path):
                self.assertEqual(digest(ROOT / path), expected)

    def test_deliberate_vote_ambiguity(self):
        rows = history.vote_rows(self.contract, self.votes, (self.votes[0], self.votes[1][::-1]))
        self.assertEqual((len(rows), len({r["parent"] for r in rows})), (12, 10))
        self.assertTrue(all(r["candidate"] == r["baseline"] for r in rows))
        self.assertEqual({r["id"] for r in rows if r["expected"] == "uncertain"},
                         {"present-05", "present-06", "absent-05", "absent-06"})
        self.assertEqual({r["id"] for r in rows if r["expected"] != r["baseline"]["outcome"]},
                         {"present-04", "absent-04"})

    def test_changed_votes_even_with_constant_totals(self):
        changed = copy.deepcopy(self.votes)
        a, b = changed[1][0], changed[1][3]
        a["observed"], b["observed"] = b["observed"], a["observed"]
        with self.assertRaisesRegex(ValueError, "baseline"):
            history.vote_rows(self.contract, changed, self.votes)
        rows = history.vote_rows(self.contract, self.votes, changed)
        self.assertEqual(sum(r["baseline"] != r["candidate"] for r in rows), 2)

    def test_missing_vote(self):
        with self.assertRaisesRegex(ValueError, "missing"):
            history.vote_rows(self.contract, self.votes, (self.votes[0], self.votes[1][:-1]))

    def test_invariants_are_separate_from_decisions(self):
        candidate = dict(self.receipt, cases=self.receipt["cases"][::-1], version="adler 0.22.0")
        rows = history.invariant_rows(self.receipt, candidate, "0.22.0")
        self.assertEqual(len({r["parent"] for r in rows}), 18)
        self.assertTrue(all(r["reference"] is None and r["expected"] is None for r in rows))
        self.assertTrue(all(r["candidate"] == r["baseline"] == dict(state="returned", outcome=None)
                            for r in rows))

    def test_incomplete_invariant_receipts(self):
        cases = self.receipt["cases"]
        for invalid in ({"cases": cases[:-1]}, {"cases": cases[:-1] + cases[:1]},
                        {"cases": [dict(cases[0], consumers={"cli": True}), *cases[1:]]},
                        {"cases": [dict(cases[0], passed=1), *cases[1:]]},
                        {"manifest_sha256": "0" * 64}, {"unresolved": False}, {"failed": 1},
                        {"saved_probe_sha256": ""}, {"version": "adler 0.20.0"}):
            with self.subTest(field=next(iter(invalid))), self.assertRaises(ValueError):
                history.check_invariants(dict(self.receipt, **invalid), "0.21.0")


if __name__ == "__main__":
    unittest.main()
