"""Paired accounting checks using miniature invented rows."""
import unittest

import paired22


def observation(name):
    if name in ("missing", "failed", "excluded", "disputed"):
        return dict(state=name, outcome=None)
    return dict(state="returned", outcome=name)


def pair(key, ref, expected, before, after, parent="one", split="left", family="alpha"):
    return dict(id=key, reference=ref, expected=expected, parent=parent, split=split,
                family=family, baseline=observation(before), candidate=observation(after))


class PairedTests(unittest.TestCase):
    def test_visible_denominators(self):
        rows = [
            pair("a", "present", "found", "found", "found"),
            pair("b", "present", "found", "found", "not_found"),
            pair("c", "present", "uncertain", "found", "uncertain"),
            pair("d", "absent", "not_found", "not_found", "not_found"),
            pair("e", "absent", "not_found", "uncertain", "found"),
            pair("f", "indeterminate", "uncertain", "uncertain", "found"),
        ]
        overall = paired22.compare(rows)["overall"]
        side = overall["candidate"]
        self.assertEqual([side[k] for k in ("tp", "tn", "fp", "fn", "abstentions")], [1] * 5)
        self.assertEqual(side["correct_abstentions"], 1)
        rates = dict(precision=(1, 2), recall=(1, 3), false_positive_rate=(1, 2),
                     decision_coverage=(4, 5), decided_accuracy=(2, 4),
                     required_decision_success=(2, 4), required_decision_coverage=(4, 4),
                     abstention_violations=(1, 2))
        for name, (n, d) in rates.items():
            self.assertEqual(side["rates"][name], dict(numerator=n, denominator=d, value=n/d))

    def test_all_states_and_single_mixed_violation(self):
        outputs = ("failed", "missing", "excluded", "disputed", "mixed", "uncertain")
        rows = [pair(k, "present", "uncertain", k, k) for k in outputs]
        side = paired22.compare(rows)["overall"]["baseline"]
        self.assertEqual(side["states"], dict(returned=2, failed=1, missing=1, excluded=1, disputed=1))
        self.assertEqual(side["present"], 4)
        self.assertEqual(side["required_abstentions"], 4)
        self.assertEqual(side["mixed"], 1)
        self.assertEqual(side["abstentions"], 1)
        self.assertEqual(side["abstention_violations"], 1)
        self.assertEqual(side["rates"]["recall"]["value"], 0)
        self.assertIsNone(side["rates"]["decided_accuracy"]["value"])

    def test_unscored_controls_and_empty_denominators(self):
        rows = [
            pair("x", "absent", None, None, None),
            pair("y", "present", None, "missing", "missing"),
            pair("z", None, None, "found", "found", parent=None),
        ]
        tables = paired22.compare(rows)
        self.assertEqual(tables["classes"]["unlabelled"]["parents"], 0)
        side = tables["overall"]["candidate"]
        self.assertEqual(side["states"]["returned"], 2)
        self.assertEqual(side["states"]["missing"], 1)
        self.assertEqual(side["empty"], 1)
        for rate in side["rates"].values():
            self.assertEqual(rate, dict(numerator=0, denominator=0, value=None))

    def test_cancelled_gains_and_losses_still_visible(self):
        rows = [
            pair("a", "present", "found", "found", "uncertain"),
            pair("b", "present", "found", "uncertain", "found", family="beta", parent="two"),
            pair("c", "absent", "uncertain", "mixed", "uncertain", parent="three", split="right"),
            pair("d", "absent", "uncertain", "uncertain", "mixed", parent="three", split="right"),
        ]
        tables = paired22.compare(rows)
        self.assertEqual(tables, paired22.compare(reversed(rows)))
        overall = tables["overall"]
        self.assertEqual(overall["cases"], 4)
        self.assertEqual(overall["parents"], 3)
        self.assertEqual(overall["baseline"], overall["candidate"])
        for field in ("gains", "losses", "abstention_gains", "abstention_losses"):
            self.assertEqual(overall["paired"][field], 1)
        self.assertEqual(tables["splits"]["right"]["parents"], 1)
        self.assertEqual(tables["families"]["beta"]["paired"]["gains"], 1)
        cell = tables["cells"]["left"]["alpha"]["present"]
        self.assertEqual(cell["paired"]["changes"], {"found_to_uncertain": 1})
        self.assertEqual(cell["paired"]["losses"], 1)

    def test_input_guards(self):
        row = pair("a", "present", "found", "found", "found")
        for extra in (row, dict(row, id="b", split="right"),
                      dict(row, id="c", candidate=dict(state="failed", outcome="found")),
                      dict(row, id="d", expected="not_found"),
                      dict(row, id="e", candidate=observation("unknown"))):
            with self.assertRaises(ValueError):
                paired22.compare([row, extra])


if __name__ == "__main__":
    unittest.main()
