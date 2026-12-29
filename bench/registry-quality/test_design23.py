"""The panel design checks support, never predicted outcomes."""
from collections import Counter
from math import sqrt
from statistics import NormalDist
import unittest
from unittest.mock import patch

import design23 as d


class DesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frame = d.population()

    def setUp(self):
        self.enterContext(patch.object(d, "population", return_value=self.frame))

    def test_disjoint_strata_cover_the_original_ceiling(self):
        self.assertEqual({k: rev for k, (rev, _) in self.frame.items()}, d.base.baseline_population())
        self.assertEqual(Counter(s for _, s in self.frame.values()),
                         dict(ranked=39, unranked_tag_gap=399, unranked_tagged=1122))

    def test_planning_counts_are_the_first_to_clear_marginal_power(self):
        plan = d.build()
        normal = NormalDist()
        self.assertEqual([p["minimum_groups"] for p in plan["endpoints"].values()], [248, 393, 437])
        for p in plan["endpoints"].values():
            n = p["minimum_groups"]
            variance = p["discordance"] - p["alternative"] ** 2
            gap = abs(p["alternative"] - p["margin"])
            for size in (n - 1, n):
                power = normal.cdf(gap * sqrt(size / variance) - normal.inv_cdf(.975))
                self.assertEqual(power >= .8, size == n)

    def test_empty_and_indeterminate_support(self):
        self.assertFalse(d.support([])["sufficient"])
        rows = [dict(site=site, group=site, id=site, reference="indeterminate") for site in self.frame]
        result = d.support(rows)
        self.assertEqual(result["indeterminate"], 1560)
        self.assertFalse(result["sufficient"])

    def test_preselection_is_label_and_order_invariant(self):
        rows = [dict(site=site, group="one", id=site, reference="present") for site in self.frame]
        selected = d.select(rows)[0]["id"]
        self.assertEqual(d.support(rows)["groups"], 1)
        for row in rows:
            if row["id"] == selected:
                row.update(reference="absent", answerable=False, prediction="uncertain")
        self.assertEqual(d.select(reversed(rows))[0]["id"], selected)
        self.assertEqual(d.support(rows)["absent"], 1)

    def test_exact_minimum_and_underrepresented_groups(self):
        rows = []
        for stratum, present, absent in zip(d.STRATA, (10, 10, 228), (10, 10, 373), strict=True):
            sites = (k for k, (_, s) in self.frame.items() if s == stratum)
            for label in ["present"] * present + ["absent"] * absent:
                site = next(sites)
                rows.append(dict(id=site, site=site, group=site, reference=label))
        self.assertTrue(d.support(rows)["sufficient"])
        self.assertEqual(d.support(rows[:-1])["reasons"], ["false_positive_rate_underpowered"])
        rows[20]["reference"], rows[-1]["reference"] = "absent", "present"
        self.assertEqual(d.support(rows)["reasons"], ["insufficient_stratum_support"])

    def test_ineligible_or_duplicate_rows_do_not_disappear_during_selection(self):
        first = dict(id="a", site=next(iter(self.frame)), group="same", reference="present")
        for changed in (dict(id="b", site="foreign"), dict(id="b", reference="disputed"),
                        dict(id="b", group=""), dict(id="b", group="other"), {}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                d.support([first, dict(first, **changed)])
