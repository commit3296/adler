"""Fictional metadata only. No snapshots, people, permissions or model outputs."""
from hashlib import sha256
import unittest

import blind23


def opaque(name):
    return sha256(name.encode()).hexdigest()


def vote(row, reviewer, reference="present", answerable=False):
    return dict(reviewer=opaque(reviewer), binding=blind23.binding(row),
                reference=reference, answerable=answerable)


def case(name="one", **fields):
    row = {key: opaque(name + key) for key in blind23.KEYS}
    row.update(site="base-" + opaque(name)[:24], split="blind", snapshot_date="2027-01-01",
               sanitization="unchanged", adjudication=None)
    row.update(fields)
    row["labels"] = [vote(row, "A"), vote(row, "B")] if row["sanitization"] == "unchanged" else []
    return row


def decision(row):
    return blind23.assess([row])[row["id"]]


class BlindTests(unittest.TestCase):
    def test_empty_and_agreement(self):
        self.assertEqual(blind23.assess([]), {})
        row = case(site="wmn-" + "e" * 24)
        self.assertEqual(decision(row), dict(status="resolved", reference="present",
                                             answerable=False, agreement=True, adjudicated=False,
                                             group=row["id"], reason=None))
        row["adjudication"] = vote(row, "C", "absent")
        with self.assertRaisesRegex(ValueError, "override"):
            decision(row)

    def test_keep_disagreement_before_adjudication(self):
        for reason, reference, answerable in (("reference", "absent", False),
                                             ("answerability", "present", True),
                                             ("combined", "absent", True)):
            with self.subTest(reason=reason):
                row = case()
                row["labels"][1] = vote(row, "B", reference, answerable)
                result = decision(row)
                self.assertEqual(result["status"], "disputed")
                self.assertEqual(result["reason"], reason + "_disagreement")
                self.assertFalse(result["agreement"])
                self.assertIsNone(result["answerable"])
                row["adjudication"] = vote(row, "C", "indeterminate")
                final = decision(row)
                self.assertEqual(final["reference"], "indeterminate")
                self.assertFalse(final["agreement"])
                self.assertTrue(final["adjudicated"])

    def test_blinding_and_reviewer_conflicts(self):
        for invalid in (dict(reviewer=opaque("A")), dict(reviewer=opaque("onecontributor")),
                        dict(reviewer="not opaque"), dict(answerable=1), dict(outcome="found"),
                        dict(reference="found"), dict(binding=opaque("other"))):
            with self.subTest(invalid=invalid):
                row = case()
                row["labels"][1].update(invalid)
                with self.assertRaises(ValueError):
                    decision(row)
        row = case()
        row["labels"][1] = vote(row, "B", "absent")
        row["adjudication"] = vote(row, "B")
        with self.assertRaisesRegex(ValueError, "conflicting reviewer"):
            decision(row)
        for n in (0, 1, 3):
            row = case()
            row["labels"] = (row["labels"] * 2)[:n]
            with self.assertRaisesRegex(ValueError, "two reviews"):
                decision(row)

    def test_case_binding_rejects_substitution_and_extra_fields(self):
        for field in ("revision", "site", "snapshot_sha256", "id", "contributor", "snapshot_date"):
            row = case()
            row[field] = case("two", snapshot_date="2027-01-02")[field]
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "stale"):
                decision(row)
        for field in ("predictions", "body", "permission", "username", "url"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "envelope"):
                decision(dict(case(), **{field: "secret"}))

    def test_sanitization(self):
        for impact in ("affected", "unknown"):
            row = case(sanitization=impact)
            result = decision(row)
            self.assertEqual(result["status"], "excluded")
            self.assertEqual(result["reason"], "sanitization_" + impact)
            self.assertIsNone(result["agreement"])
            row["labels"] = [vote(row, "A"), vote(row, "B")]
            with self.assertRaises(ValueError):
                decision(row)

    def test_connected_components_across_months(self):
        first = case()
        middle = case("two", source=first["source"], snapshot_date="2027-02-01")
        last = case("three", template=middle["template"], snapshot_date="2027-03-31")
        other = case("four")
        rows = [first, middle, last, other]
        out = blind23.assess(rows)
        self.assertEqual(out, blind23.assess(reversed(rows)))
        self.assertEqual(len({out[r["id"]]["group"] for r in rows[:3]}), 1)
        self.assertNotEqual(out[other["id"]]["group"], out[last["id"]]["group"])

    def test_public_and_development_leakage(self):
        current = case()
        for field in blind23.LINKS:
            older = case("two", split="development", snapshot_date="2026-12-31",
                         **{field: current[field]})
            public = {k: older[k] for k in blind23.KEYS}
            public["split"] = "public"
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, "overlap"):
                    blind23.assess([current, older])
                with self.assertRaisesRegex(ValueError, "overlap"):
                    blind23.assess([current], prior=[public])
        for key in ("id", "snapshot_sha256"):
            with self.assertRaisesRegex(ValueError, "duplicate"):
                blind23.assess([current, case("two", **{key: current[key]})])

    def test_time_windows_and_envelopes(self):
        for value in ("2026-12-31", "2027-04-01", "2027-02-29", "20270101", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                decision(case(snapshot_date=value))
        for fields in (dict(split="development"), dict(split="public"), dict(site="unknown"),
                       dict(source="raw"), dict(template=None)):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                decision(case(**fields))
