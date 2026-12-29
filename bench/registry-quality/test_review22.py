"""Offline operational receipt tests. No Git, Rust or registry access required."""
from copy import deepcopy
from datetime import date
import json
import unittest
from unittest.mock import patch

from review21 import memberships
from review22 import receipt, report, verify


class OperationalReview(unittest.TestCase):
    def setUp(self):
        self.rows = {
            "base-a": {"id": "base-a", "disposition": "default", "rule_revision": "a"},
            "base-b": {"id": "base-b", "disposition": "default", "rule_revision": "b"},
        }
        self.states = {"base-a": "compiled", "base-b": "none"}
        self.census = {"as_of": "2026-12-28", "cohorts": {
            name: {"entries": 2, "plaintext_blocked": 0,
                   "constraints": {"compiled": 1, "none": 1},
                   "validation": {"current": 1, "expired": 0, "unknown": 1},
                   "maintenance": {"recent": 0, "stale": 0, "unknown": 2}}
            for name in memberships(self.rows)}}
        self.frozen = receipt(self.census, self.rows, set(), self.states)

    def test_per_id_roster_detects_swapped_states_and_equal_count_replacements(self):
        for mutation in ("swap", "replace", "revision"):
            rows, states = deepcopy(self.rows), dict(self.states)
            if mutation == "swap":
                states["base-a"], states["base-b"] = states["base-b"], states["base-a"]
            elif mutation == "replace":
                rows["base-c"] = dict(rows.pop("base-a"), id="base-c")
                states["base-c"] = states.pop("base-a")
            else:
                rows["base-b"]["rule_revision"] = "c"
            changed = receipt(self.census, rows, set(), states)
            with self.subTest(mutation=mutation), self.assertRaisesRegex(ValueError, "roster"):
                verify(self.census, changed, self.census, self.frozen)

    def test_reordering_preserves_the_aggregate_receipt(self):
        rows = dict(reversed(self.rows.items()))
        states = dict(reversed(self.states.items()))
        actual = receipt(self.census, rows, set(), states)
        verify(self.census, actual, self.census, self.frozen)
        self.assertNotIn("base-a", json.dumps(actual))

    def test_unknown_state_missing_id_and_missing_cohort_fail(self):
        for states in ({"base-a": "none"}, dict(self.states, **{"base-a": "unknown"})):
            with self.assertRaises(ValueError):
                receipt(self.census, self.rows, set(), states)
        del self.census["cohorts"]["enabled"]
        with self.assertRaises(ValueError):
            receipt(self.census, self.rows, set(), self.states)

    def test_different_dates_and_false_cohort_totals_fail(self):
        archived = dict(self.census, as_of="2026-12-29")
        with self.assertRaisesRegex(ValueError, "dates"):
            verify(self.census, self.frozen, archived, self.frozen)
        for key in ("validation", "maintenance", "constraints"):
            changed = deepcopy(self.census)
            changed["cohorts"]["enabled"][key].clear()
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "reconcile"):
                receipt(changed, self.rows, set(), self.states)

    def test_same_date_check_compares_all_fields_and_preserves_json_types(self):
        for field in ("current", "unknown"):
            changed = deepcopy(self.census)
            changed["cohorts"]["raw"]["validation"][field] = True
            with self.assertRaisesRegex(ValueError, "archive"):
                verify(self.census, self.frozen, changed, self.frozen)

    def test_operational_run_is_separate_from_archive(self):
        census = dict(self.census, as_of="2027-01-01")
        with patch("review22.native_review", return_value=(census, self.rows, set(), self.states)), \
                patch("review22.read_json", side_effect=AssertionError("unexpected archive read")):
            result = report(date(2027, 1, 1))
        self.assertEqual(result["receipt"]["as_of"], "2027-01-01")
        self.assertNotEqual(result["receipt"]["census_sha256"], self.frozen["census_sha256"])
