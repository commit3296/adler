"""Negative controls independent of Cargo and network access."""
from collections import Counter
import unittest

import lab08 as lab
from fixtures08 import cases, digest, encode, requests


class BindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.groups = cases()

    def test_opaque_requests_have_no_labels(self):
        keys = set()
        for group, rows in self.groups.items():
            for item in requests(rows, group):
                self.assertEqual(set(item), {"id", "payload"})
                self.assertRegex(item["id"], "^[0-9a-f]{64}$")
                self.assertNotIn(item["id"], keys)
                keys.add(item["id"])
                for label in ("expected", "condition", "reference", "split", "variant"):
                    self.assertNotIn(f'"{label}":', item["payload"])
        self.assertEqual(len(keys), 610)

    def test_crossed_matrix(self):
        pairs = Counter()
        for row in self.groups["matrix"]:
            f = row["fixture"]
            schema, dated = f.get("schema_version"), "created_at_ms" in f
            pairs[row["reference"], schema, dated] += 1
            if dated:
                self.assertEqual(f["created_at_ms"], 1798416000000)
            self.assertEqual(row["reject"], not dated and schema in (3, 4, 5))
        self.assertEqual(len(pairs), 36)
        self.assertEqual(set(pairs.values()), {10})

    def test_join_is_order_independent_and_rejects_invalid_receipts(self):
        batch = requests(self.groups["response_controls"][:3], "controls")
        replies = [dict(id=r["id"], sha256=digest(r["payload"])) for r in batch]
        lab.faults(batch, replies)
        self.assertEqual(len(lab.join(batch, list(reversed(replies)))), 3)
        for bad in [[], ["found", "not_found", "uncertain"], [None], [*replies, replies[0]],
                    [dict(r, sha256=None) for r in replies]]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                lab.join(batch, bad)
        with self.assertRaises(ValueError):
            lab.join([*batch, batch[0]], replies)
        with self.assertRaises(ValueError):
            lab.join([dict(batch[0], payload=batch[0]["payload"]+" "), *batch[1:]], replies)

    def test_mock_with_copied_envelopes_fails_all_non_original_orders(self):
        rows = self.groups["response_controls"]
        pattern = ["found", "not_found", "uncertain"] * 10
        for order in lab.ORDERS:
            accepted = []
            for row, guess in zip(lab.ordered(rows, order), pattern, strict=True):
                try:
                    lab.control(row, dict(id="x", sha256="y", outcome=guess))
                    accepted.append(row)
                except ValueError:
                    pass
            self.assertEqual(len(accepted) == len(rows), order == "original")

    def test_only_declared_missing_time_rejections_count(self):
        case = next(r for r in self.groups["matrix"] if r["reject"])
        revisions = {digest(encode(case["fixture"])): None}
        receipt = dict(id="x", sha256="y", rejected="missing_time")
        lab.saved(case, receipt, revisions)
        with self.assertRaises(ValueError):
            lab.saved(case, dict(receipt, rejected="unexpected"), revisions)

    def test_context_fields_are_individually_required_and_typed(self):
        case = next(r for r in self.groups["matrix"] if r["reference"] == "absent"
                    and r["fixture"].get("schema_version") == 1 and "created_at_ms" in r["fixture"])
        fixture = case["fixture"]
        revision = "a"*64
        revisions = {digest(encode(fixture)): revision}
        report = dict(schema_version=6, revision=revision, username=fixture["username"],
                      summary=dict(fixture["summary"], total=1),
                      execution=dict(selected=1, completed=1, unresolved=0, cancelled=0,
                                     unreturned=0, excluded=None, status="finished"))
        row = dict(id="x", sha256="y", score_model=3, timestamp=fixture["created_at_ms"],
                   source_schema=1, report=report)
        lab.saved(case, row, revisions)
        for k in row:
            with self.subTest(missing=k), self.assertRaises(ValueError):
                lab.saved(case, {a: v for a, v in row.items() if a != k}, revisions)
        for k, v in [("timestamp", None), ("timestamp", float(row["timestamp"])),
                     ("source_schema", True), ("source_schema", 5), ("score_model", 3.0),
                     ("score_model", 2)]:
            with self.subTest(k=k, v=v), self.assertRaises(ValueError):
                lab.saved(case, dict(row, **{k: v}), revisions)
        for k, v in [("schema_version", 6.0), ("schema_version", 5), ("undated", 0),
                     ("undated", True), ("revision", None), ("revision", "b"*64)]:
            with self.subTest(k=k, v=v), self.assertRaises(ValueError):
                lab.saved(case, dict(row, report=dict(report, **{k: v})), revisions)
