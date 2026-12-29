"""Synthetic controls for local lineage review. No Git or network required."""
import json
import unittest
from unittest.mock import patch

import lineage22 as lineage


def snapshot(*names, template="A", tags=()):
    return {"sites": [{"name": name, "url": template, "tags": tags} for name in names]}


class LineageTests(unittest.TestCase):
    first = next(iter(lineage.IMPORTS))

    def decision(self, snapshots, messages=None):
        trace = lineage.track({"Example"}, snapshots)["Example"]
        anchor = trace["templates"][0][1]
        if messages is None:
            messages = {self.first: "Imported Example from Sherlock"}
        return lineage.classify("Example", trace, anchor, messages)

    def test_dated_registry_notice_alone_cannot_name_a_source(self):
        row = self.decision([(lineage.INITIAL, snapshot("Example"))])
        self.assertEqual(row["disposition"], "unresolved")
        self.assertIsNone(row["upstream"])

    def test_named_import_with_continuity(self):
        row = self.decision([(self.first, snapshot("Example")),
                             ("next", snapshot("Example", tags=["source:local"]))])
        self.assertEqual(row["disposition"], "confirmed")
        self.assertEqual(row["upstream"], "sherlock")
        self.assertEqual(row["first_commit"], self.first)
        self.assertEqual(len(row["rules"]), 1)

    def test_missing_named_evidence(self):
        for message in ("Sherlock", "Imported Example", "Sherlock ExampleTwo", "Sherlockian Example", ""):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, "missing subject"):
                self.decision([(self.first, snapshot("Example"))], {self.first: message})

    def test_rule_reversion_does_not_restore_continuity(self):
        row = self.decision([(self.first, snapshot("Example")),
                             ("middle", snapshot("Example", tags=["updated"])),
                             ("latest", snapshot("Example"))])
        self.assertIsNone(row["upstream"])
        self.assertEqual(len(row["rules"]), 3)

    def test_changed_template_chain_and_unreviewed_change(self):
        chain = [(lineage.INITIAL, snapshot("Example")),
                 ("9539a56", snapshot("Example", template="B")),
                 ("1a3b8db", snapshot("Example", template="C"))]
        row = self.decision(chain)
        self.assertEqual(row["batch"], "changed")
        self.assertEqual(row["template_changes"], ["9539a56", "1a3b8db"])
        self.assertEqual(row["disposition"], "unresolved")
        with self.assertRaisesRegex(ValueError, "transition"):
            self.decision([chain[0], chain[-1]])
        with self.assertRaisesRegex(ValueError, "reversal"):
            self.decision([*chain, ("revert", snapshot("Example"))])

    def test_duplicate_name_missing_name_and_discontinuity(self):
        for snapshots in ([snapshot("Example", "Example")], [snapshot("Other")],
                          [snapshot("Example"), snapshot(), snapshot("Example")]):
            with self.subTest(snapshots=snapshots), self.assertRaises(ValueError):
                lineage.track({"Example"}, enumerate(snapshots))

    def test_aggregate_binds_identity_without_exposing_rows(self):
        row = self.decision([(self.first, snapshot("Example"))])
        receipt = lineage.receipt({"private-id": row})
        payload = json.dumps(receipt)
        for hidden in ("private-id", "Example", row["rule_revision"]):
            self.assertNotIn(hidden, payload)
        for changed in ({"another-id": row}, {"private-id": dict(row, reviewer="changed")},
                        {"private-id": dict(row, upstream=None)}):
            with patch.object(lineage, "review", return_value=changed), \
                    patch.object(lineage, "read_json", return_value=receipt), \
                    self.assertRaisesRegex(ValueError, "receipt"):
                lineage.verified_rows()

    def test_unknown_disposition_or_batch_rejected(self):
        row = self.decision([(self.first, snapshot("Example"))])
        for key in ("batch", "disposition"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                lineage.receipt({"id": dict(row, **{key: "unknown"})})
