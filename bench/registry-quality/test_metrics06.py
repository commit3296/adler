"""Adversarial accounting checks with synthetic labels and no runner dependency."""

from hashlib import sha256
import json
import unittest

from metrics06 import compare


def case(key, ref="present", expected="found", **overrides):
    row = dict(id=key, family="redirect", split="sealed", source_group="fixture",
               reference=ref, condition="clean", expected=expected, variant=None, parent=None,
               disputed=False, exclusion=None, fixture_sha256=sha256(key.encode()).hexdigest(),
               fixture={"outcomes": [{}, {}]})
    return {**row, **overrides}


def obs(row, outcome=None, reason=None, stage=None, **extra):
    return dict(id=row["id"], fixture_sha256=row["fixture_sha256"],
                outcome=outcome or row["expected"], reason=reason, stage=stage, **extra)


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.pos = case("p")
        self.neg = case("n", "absent", "not_found")
        self.control = case("u", "indeterminate", "uncertain")
        self.rows = [self.pos, self.neg, self.control]
        self.good = list(map(obs, self.rows))

    def test_support_and_permutation(self):
        report = compare(self.rows, self.good, self.good[::-1])
        self.assertEqual(report["violations"], [])
        self.assertEqual(report["review_required"], [])
        self.assertEqual(report["transition_counts"], {"correct_to_correct": 2, "uncertain_to_uncertain": 1})
        self.assertEqual(report, json.loads(json.dumps(report, allow_nan=False)))
        split = report["splits"]["sealed"]
        self.assertEqual(len(split["sources"]), 1)
        self.assertEqual(len(split["unevaluated_families"]), 4)
        self.assertEqual(split["macro"]["candidate"]["coverage"], {"mean": 1, "families": 1})
        self.assertIsNone(split["families"]["username"]["candidate"]["rates"]["coverage"])
        self.assertEqual(split["row_weighted"]["candidate"]["binary"]["eligible"], 2)

    def test_exclusions_disputes_and_variants(self):
        rows = [*self.rows, case("x", exclusion="impossible"),
                case("d", disputed=True), case("v", parent="p", variant="schema")]
        data = self.good + [obs(rows[4], "not_found"), obs(rows[5])]
        report = compare(rows, data, data)
        self.assertEqual((report["requested"], report["eligible"], report["disputed"]), (6, 5, 1))
        self.assertEqual(report["excluded"], {"x": "impossible"})
        self.assertEqual(report["variants"], 1)
        split = report["splits"]["sealed"]
        self.assertEqual(split["row_weighted"]["candidate"]["binary"]["eligible"], 2)
        self.assertEqual(split["variants"]["candidate"]["binary"]["eligible"], 1)
        self.assertEqual(report["violations"], [])
        with self.assertRaises(ValueError):
            compare(rows, data + [obs(rows[3])], data)

    def test_errors_preserve_denominator_and_split_missing_from_failed(self):
        data = [obs(self.pos, "failed", "bad_json", "decode"), self.good[2]]
        report = compare(self.rows, self.good, data)
        candidate = report["execution"]["candidate"]
        self.assertEqual([candidate[k] for k in ("eligible", "attempted", "returned", "missing", "failed")],
                         [3, 2, 1, 1, 1])
        self.assertEqual(candidate["errors_by_stage"]["failed"], {"decode": 1})
        self.assertEqual(candidate["rates"]["coverage"], 0)
        self.assertIsNone(candidate["rates"]["precision"])
        self.assertIsNone(candidate["rates"]["accuracy_decided"])
        self.assertTrue(report["violations"])
        data.append(obs(self.neg, "missing", "empty_output", "execution"))
        self.assertEqual(compare(self.rows, data, self.good)["execution"]["baseline"]["attempted"], 3)

    def test_no_hiding_wrong_decisions_by_abstaining(self):
        before = [self.good[0], obs(self.neg, "found"), self.good[2]]
        after = [obs(r, "uncertain", "deadline") for r in self.rows]
        report = compare(self.rows, before, after)
        self.assertEqual(report["transition_counts"]["wrong_to_uncertain"], 1)
        self.assertEqual(report["transition_counts"]["correct_to_uncertain"], 1)
        self.assertEqual(report["execution"]["candidate"]["abstention_reasons"]["absent"], {"deadline": 1})
        self.assertEqual(sum("coverage dropped" in v for v in report["violations"]), 2)
        self.assertEqual(report["execution"]["baseline"]["rates"]["fp_per_absent"], 1)

    def test_both_errors_and_definite_on_indeterminate(self):
        candidate = [obs(self.pos, "not_found"), obs(self.neg, "found"), obs(self.control, "found")]
        report = compare(self.rows, self.good, candidate)
        score = report["execution"]["candidate"]
        self.assertEqual((score["binary"]["fp"], score["binary"]["fn"]), (1, 1))
        self.assertEqual(score["definite_when_abstention_required"], 1)
        self.assertEqual(len(report["violations"]), 3)

    def test_mixed_rows_are_defects_even_when_probe_abstains(self):
        counts = {"found": 1, "not_found": 1, "uncertain": 0}
        mixed = obs(self.control, "uncertain", "mixed_rows", mixed_counts=counts)
        old = self.good[:2] + [mixed]
        report = compare(self.rows, old, self.good)
        self.assertEqual(report["execution"]["baseline"]["mixed_rows"], 1)
        self.assertEqual(report["execution"]["baseline"]["mixed_counts"], counts)
        self.assertEqual(report["review_required"], ["u"])
        self.assertEqual(report["violations"], [])
        self.assertTrue(compare(self.rows, old, old)["violations"])
        for bad in (None, dict(counts, found=2), dict(counts, found=True), dict(counts, found=0, not_found=2)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                compare(self.rows, [dict(mixed, mixed_counts=bad)], self.good)

    def test_cross_split_or_invalid_inputs(self):
        overlap = [self.pos, dict(self.neg, split="development")]
        self.assertEqual(compare(overlap, self.good[:2], self.good[:2])["source_overlap"], ["fixture"])
        for wrong in (self.good * 2, [dict(self.good[0], fixture_sha256="0" * 64)],
                      [obs(self.neg, "invalid")], [obs(self.neg, "failed")]):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                compare(self.rows, self.good, wrong)
        for bad in (dict(self.pos, expected="not_found"), dict(self.control, expected="found"),
                    dict(self.pos, variant="order", parent="unknown")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                compare([bad], [], [])
        self.assertTrue(compare([], [], [])["violations"])
