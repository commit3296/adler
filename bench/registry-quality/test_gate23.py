"""Integration of reviewed vote changes, snapshot comparison and control scoring."""
import unittest
from unittest.mock import patch

import compare
import controls23
import gate23
import historical22
import policy23
import replay23
import snapshot
from merge_audit import read_json


class GateTests(unittest.TestCase):
    def setUp(self):
        self.current = historical22.vote_contract()
        self.current.update(release_commit=None, input_sha256=read_json(snapshot.HERE / "input_review.json"))
        self.votes = read_json(policy23.PAIRS)["votes"]

    def test_reviewed_correction_through_snapshot_comparison(self):
        next(r for r in self.votes if r["id"] == "present-04")["candidate"]["outcome"] = "found"
        approval = list(policy23.evaluate(self.votes)["changes"].values())
        with self.assertRaisesRegex(ValueError, "disagree"):
            gate23.historical(self.current, self.votes, dict(approved=approval))
        next(c for c in self.current["cases"] if c["id"] == "present-04")["observed"] = "found"
        self.current["synthetic"].update(tp=4, fn=0)
        compare.validate_cases(self.current["cases"], self.current["synthetic"])
        with self.assertRaisesRegex(ValueError, "review"):
            gate23.historical(self.current, self.votes, dict(approved=[]))
        result = gate23.historical(self.current, self.votes, dict(approved=approval))
        self.assertEqual((result["gains"], result["losses"]), (1, 0))

    def test_metadata_and_input_reviews_still_required(self):
        for change in (dict(metadata_script_sha256="0" * 64), dict(input_sha256=dict.fromkeys(compare.FILES, "0" * 64))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                gate23.historical(dict(self.current, **change), self.votes, dict(approved=[]))

    def test_design_checked_before_collecting_answers(self):
        rows = controls23.rows()
        gate23.verify(gate23.FREEZE, gate23.preflight(rows))
        with patch.object(gate23, "FREEZE", gate23.RESULT), patch.object(replay23, "votes") as run:
            with self.assertRaisesRegex(ValueError, "stale"):
                gate23.run(rows, None)
            run.assert_not_called()

    def test_extra_faults_and_same_count_swaps_fail(self):
        rows = controls23.rows()
        answers = {row["id"]: row["expected"] for row in rows}
        self.assertEqual(gate23.score(rows, answers)["matched"], 144)
        key = rows[0]["id"]
        other = next(k for k, value in answers.items() if value != answers[key])
        for changed in (dict(answers, variant="found"), {**answers, key: None},
                        {**answers, key: answers[other], other: answers[key]}):
            with self.assertRaises(ValueError):
                gate23.score(rows, changed)
