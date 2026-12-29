"""Negative controls for the offline stage 10 adapter boundary."""
import unittest
from unittest.mock import patch

import replay22
from fixtures08 import digest


class ReplayTests(unittest.TestCase):
    def test_binding(self):
        with self.assertRaisesRegex(ValueError, "unbound"):
            replay22.requests([dict(id="a", fixture={}, fixture_sha256=digest("[]"))])

    def test_mixed_is_never_an_abstention(self):
        self.assertEqual(replay22.verdict(dict(outcome="uncertain", mixed_counts={})), "mixed")
        self.assertEqual(replay22.verdict(dict(outcome="uncertain")), "uncertain")
        self.assertIsNone(replay22.verdict(dict(outcome="missing")))

    def test_drop_requires_valid_original(self):
        row = dict(fixture=dict(drop_reply_for="a", source_sha256=digest("{}")))
        replies = {"a": dict(id="a", sha256=digest("{}"))}
        batch = {"a": dict(id="a", payload="{}")}
        replay22.drop_reply(row, replies, batch)
        replies["a"]["sha256"] = digest("[]")
        with self.assertRaisesRegex(ValueError, "target"):
            replay22.drop_reply(row, replies, batch)
        row["fixture"]["source_sha256"] = digest("[]")
        with self.assertRaisesRegex(ValueError, "mismatched"):
            replay22.drop_reply(row, replies, batch)

    def test_repeat_cannot_consume_again(self):
        for status, flag in (("regression_only", True), ("frozen_unscored", False)):
            with patch.object(replay22.holdout22, "check", return_value=dict(status=status)):
                with self.assertRaisesRegex(ValueError, "first-use"):
                    replay22.collect(None, None, flag)

    def test_wrong_reason_or_offset_rejected(self):
        row = dict(fixture=dict(outcomes=[{}, {}]), fixture_sha256="hash", variant="conflict",
                   expected_issue="conflict", expected_reason="invalid_saved_outcome")
        issue = dict(kind="conflict", offsets=[0, 1])
        current = dict(report=dict(integrity=dict(source_rows=2, definite_sites=0, issues=[issue])))
        value = dict(outcome="uncertain", reason="invalid_saved_outcome")
        with patch.object(replay22.projection07, "project", return_value=value), patch.object(
                replay22.lab08, "saved"):
            self.assertEqual(replay22.candidate_saved(row, current, "revision"), "uncertain")
            issue["offsets"] = [0]
            with self.assertRaises(ValueError):
                replay22.candidate_saved(row, current, "revision")
            issue["offsets"] = [0, 1]
            value["reason"] = "deadline"
            with self.assertRaises(ValueError):
                replay22.candidate_saved(row, current, "revision")
