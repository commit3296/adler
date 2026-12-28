"""Cohort locks and metamorphic relationships, without invoking the product."""
from collections import Counter
import itertools
import unittest

import cohort06 as cohort


class CohortTests(unittest.TestCase):
    def test_cartesian_coverage(self):
        rows = cohort.load_cases()
        dimensions = ("split", "family", "reference", "condition")
        expected = itertools.product(cohort.SPLITS, cohort.FAMILIES,
                                     cohort.REFERENCES, cohort.CONDITIONS)
        cells = [tuple(row[key] for key in dimensions) for row in rows if row["variant"] is None]
        self.assertCountEqual(cells, expected)
        self.assertEqual(len(cells), 180)
        self.assertEqual(len(rows), 220)
        self.assertFalse(any(row["exclusion"] or row["disputed"] for row in rows))
        self.assertEqual(len({r["fixture_sha256"] for r in rows}), len(rows))

    def test_conditional_expectations_do_not_relabel_the_reference(self):
        for row in cohort.load_cases():
            reference = row["reference"]
            if row["condition"] in ("clean", "undated"):
                expected = {"present": "found", "absent": "not_found",
                            "indeterminate": "uncertain"}[reference]
            else:
                expected = "uncertain"
            self.assertEqual(row["expected"], expected, row["id"])
            scan = row["fixture"]
            first = scan["outcomes"][0]
            if row["condition"] == "missing":
                self.assertNotIn("reason", first)
            if row["condition"] == "invalid":
                self.assertEqual(first["site"], "")
            if row["condition"] == "interrupted":
                self.assertEqual(first["reason"], "scheduler_closed")
            self.assertEqual("created_at_ms" not in scan, row["condition"] == "undated")

    def test_variants_remain_linked_to_unchanged_source(self):
        by_id = {case["id"]: case for case in cohort.load_cases()}
        kinds = Counter()
        for case in by_id.values():
            if not case["variant"]:
                self.assertIsNone(case["parent"])
                continue
            variant = case["variant"]
            kinds[variant] += 1
            parent = by_id[case["parent"]]
            for key in ("source_group", "family", "split", "reference", "condition", "expected"):
                self.assertEqual(case[key], parent[key])
            older = parent["fixture"]
            current = case["fixture"]
            if variant == "order":
                self.assertEqual(current["outcomes"], older["outcomes"][::-1])
            elif variant == "duplicate":
                self.assertEqual(current["outcomes"], older["outcomes"] * 2)
            elif variant == "reuse":
                fresh = older["outcomes"][0]["confidence"]
                reused = current["outcomes"][0]["confidence"]
                self.assertEqual(fresh["origin"], "fresh")
                self.assertEqual(reused, dict(fresh, origin="reused"))
            elif variant == "schema":
                self.assertEqual(current, dict(older, schema_version=1))
        self.assertEqual(kinds, dict.fromkeys(cohort.VARIANTS, 10))

    def test_source_controls_and_disjoint_splits(self):
        data = cohort.read_manifest()
        self.assertFalse(any(cohort.intersections(data["sources"]).values()))
        controls = cohort.controls()
        self.assertEqual(len(controls), 30)
        self.assertCountEqual(((row["source_group"], row["reference"]) for row in controls),
                              itertools.product([s["source_group"] for s in data["sources"]],
                                                cohort.REFERENCES))
        for key in ("template", "signals", "source_group"):
            changed = cohort.read_manifest()
            sources = changed["sources"]
            sources[-1][key] = sources[0][key]
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "crosses splits|duplicate source"):
                cohort.validate(changed)

    def test_freeze_binds_claims_inputs_and_labels(self):
        for key in ("reviewer", "licence", "date", "privacy_scope"):
            data = cohort.read_manifest()
            del data["provenance"][key]
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "unreviewed"):
                cohort.validate(data)
        data = cohort.read_manifest()
        data["policy"]["conflict"]["present"] = "found"
        with self.assertRaisesRegex(ValueError, "unreviewed"):
            cohort.validate(data)
        data = cohort.read_manifest()
        data["fixture_sha256"].popitem()
        with self.assertRaisesRegex(ValueError, "saved fixture"):
            cohort.validate(data)
        data = cohort.read_manifest()
        card = next(iter(data["sources"][0]["observations"].values()))
        card["status"] = 299
        with self.assertRaisesRegex(ValueError, "control inputs"):
            cohort.validate(data)
        directory = data["sources"][0]["directory"]
        directory["present"] = directory["absent"]
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            cohort.validate(data)
