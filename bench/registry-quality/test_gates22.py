"""Stage 10 gate faults with invented outcomes. No production calls or first use."""
import unittest
from unittest.mock import patch

import gates22


def observation(outcome=None, state="returned"):
    return dict(state=state, outcome=outcome)


def hypothetical(roster):
    suites = {}
    for name, cases in roster.items():
        rows = []
        for key, (parent, split, family, reference, expected) in cases.items():
            outcome = expected
            if name == "votes" and key.endswith("-04"):
                outcome = "found" if reference == "absent" else "not_found"
            state = "missing" if name == "accounting" else "returned"
            rows.append(dict(id=key, parent=parent, split=split, family=family, reference=reference,
                             expected=expected, baseline=observation(outcome, state),
                             candidate=observation(outcome, state)))
        suites[name] = rows
    return suites


class GateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.roster = gates22._roster()

    def setUp(self):
        self.rows = hypothetical(self.roster)
        self.primary = self.rows["primary"]
        # Reuse only frozen metadata across mutations.
        roster = patch.object(gates22, "_roster", return_value=self.roster)
        roster.start()
        self.addCleanup(roster.stop)

    def reviewed(self):
        changes = gates22.changes(self.rows)
        return gates22.evaluate(self.rows, [item["sha256"] for item in changes.values()])

    def test_controls(self):
        result = gates22.evaluate(self.rows)
        self.assertTrue(result["release"], result["violations"])
        self.assertEqual(result["accuracy"]["status"], "unproven")
        self.assertEqual(result["changes"], {})

    def test_missing_each_suite(self):
        for suite, rows in self.rows.items():
            with self.subTest(suite=suite):
                removed = rows.pop()
                self.assertFalse(self.reviewed()["release"])
                rows.append(removed)

    def test_historical_exceptions_are_fixed_by_id(self):
        for key in ("present-04", "absent-04", "present-05", "absent-06"):
            with self.subTest(key=key):
                row = next(r for r in self.rows["votes"] if r["id"] == key)
                before = row["candidate"]
                row["candidate"] = observation("found" if row["reference"] == "present" else "not_found")
                self.assertFalse(self.reviewed()["release"])
                row["candidate"] = before

    def test_missing_failure_dispute_and_exclusion(self):
        for side in ("baseline", "candidate"):
            for state in ("missing", "failed", "disputed", "excluded"):
                with self.subTest(side=side, state=state):
                    row = self.rows["saved_projections"][0]
                    before = row[side]
                    row[side] = observation(state=state)
                    self.assertFalse(self.reviewed()["release"])
                    row[side] = before

    def test_empty_projection_and_missing_output_differ(self):
        empty = next(r for r in self.rows["saved"] if r["expected"] is None)
        missing = self.rows["accounting"][0]
        empty["candidate"], missing["candidate"] = missing["candidate"], empty["candidate"]
        self.assertFalse(self.reviewed()["release"])

    def test_trivial_candidates(self):
        for definite in (False, True):
            for row in self.primary:
                outcome = "not_found" if row["reference"] == "absent" else "found"
                row["candidate"] = observation(outcome if definite else "uncertain")
            self.assertFalse(self.reviewed()["release"])

    def test_each_supported_cell(self):
        cells = {}
        for row in self.primary:
            cells.setdefault((row["split"], row["family"], row["reference"], row["expected"]), row)
        self.assertEqual(len(cells), 50)
        for key, row in cells.items():
            with self.subTest(cell=key):
                before = row["candidate"]
                row["candidate"] = observation("mixed" if row["expected"] == "uncertain" else "uncertain")
                result = self.reviewed()
                self.assertFalse(result["release"])
                self.assertEqual(result["accuracy"]["losses"], int(row["expected"] != "uncertain"))
                row["candidate"] = before

    def test_false_definite(self):
        for kind, opposite in (("found", "not_found"), ("not_found", "found")):
            row = next(r for r in self.primary if r["expected"] == kind)
            row["candidate"] = observation(opposite)
            self.assertFalse(self.reviewed()["release"])
            row["candidate"] = observation(kind)

    def test_equal_totals_hide_cell_regression(self):
        left, right = (next(r for r in self.primary if r["expected"] == "found" and
                            r["split"] == split) for split in ("development", "sealed"))
        left["candidate"] = observation("uncertain")
        right["baseline"] = observation("uncertain")
        result = self.reviewed()
        self.assertFalse(result["release"])
        self.assertEqual(result["accuracy"]["losses"], 1)
        self.assertEqual(result["accuracy"]["gains"], 1)
        self.assertIn("required decision coverage dropped in a supported cell",
                      result["accuracy"]["reasons"])

    def test_review_binds_change_identity(self):
        a, b = [r for r in self.primary if r["expected"] == "found"][:2]
        a["baseline"] = observation("uncertain")
        self.assertFalse(gates22.evaluate(self.rows)["release"])
        result = self.reviewed()
        self.assertTrue(result["release"])
        self.assertEqual(result["accuracy"]["gains"], 1)
        self.assertEqual(result["accuracy"]["status"], "unproven")
        digest = result["changes"]["primary"]["sha256"]
        self.primary.reverse()
        self.assertTrue(gates22.evaluate(self.rows, [digest])["release"])
        a["baseline"], b["baseline"] = b["baseline"], a["baseline"]
        self.assertFalse(gates22.evaluate(self.rows, [digest])["release"])

    def test_swapped_metadata(self):
        left, right = self.rows["response_controls"][:2]
        left["reference"], right["reference"] = right["reference"], left["reference"]
        self.assertFalse(self.reviewed()["release"])

    def test_compatibility_change_never_counts_as_primary_gain(self):
        row = next(r for r in self.rows["saved"] if r["expected"] == "uncertain")
        row["baseline"] = observation("mixed")
        result = self.reviewed()
        self.assertTrue(result["release"])
        self.assertEqual(result["changes"]["saved"]["count"], 1)
        self.assertEqual(result["accuracy"]["gains"], 0)
        row["candidate"] = observation("mixed")
        self.assertFalse(self.reviewed()["release"])

    def test_empty_output_cannot_replace_a_requested_answer(self):
        row = self.rows["response_controls"][0]
        row["baseline"] = observation()
        self.assertFalse(self.reviewed()["release"])


if __name__ == "__main__":
    unittest.main()
