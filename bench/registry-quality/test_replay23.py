"""Exercise the offline adapter with tiny independent fixtures and fake Rust output."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from fixtures08 import digest, encode
import replay23


def example(name, status):
    fixture = dict(status=status, body="", username="fiction",
                   final_url="https://test.invalid/", signals=[])
    return dict(id=name, expected="uncertain", fixture=fixture,
                fixture_sha256=digest(encode(fixture)))


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.rows = [example("one", 200), example("two", 404)]
        self.check = self.enterContext(patch.object(replay23.controls23, "preflight"))
        self.run = self.enterContext(patch.object(replay23.subprocess, "run"))
        self.run.side_effect = self.respond
        self.mutate = lambda replies: replies

    def respond(self, command, *, env, **kwargs):
        root = Path(env["ADLER_LAB08"])
        batch = json.loads((root / "controls.json").read_bytes())
        replies = []
        for request in batch:
            self.assertEqual(set(request), {"id", "payload"})
            self.assertNotIn(request["id"], ("one", "two"))
            payload = request["payload"]
            status = json.loads(payload)["status"]
            replies.append(dict(id=request["id"], sha256=digest(payload),
                                outcome="found" if status == 200 else "uncertain"))
        (root / "controls.out").write_text(encode(self.mutate(replies[::-1])))

    def test_blind_reordered_results(self):
        self.assertEqual(replay23.controls(self.rows), {"one": "found", "two": "uncertain"})
        self.check.assert_called_once_with(self.rows)

    def test_fail_before_rust(self):
        self.check.side_effect = ValueError("leakage")
        with self.assertRaisesRegex(ValueError, "leakage"):
            replay23.controls(self.rows)
        self.check.side_effect = None
        self.rows[0]["fixture"]["status"] = 201
        with self.assertRaisesRegex(ValueError, "unbound"):
            replay23.controls(self.rows)
        self.run.assert_not_called()

    def test_missing_repeated_stale_or_malformed_replies(self):
        for mutate in (
            lambda r: r[1:],
            lambda r: [r[0], r[0]],
            lambda r: [dict(r[0], sha256=r[1]["sha256"]), r[1]],
            lambda r: [dict(r[0], outcome=None), r[1]],
            lambda r: [dict(r[0], outcome="missing"), r[1]],
            lambda r: [dict(r[0], expected="found"), r[1]],
        ):
            self.mutate = mutate
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                replay23.controls(self.rows)

    def test_same_payload_prior_run_cannot_substitute(self):
        cache = []

        def save_first(replies):
            if not cache:
                cache.extend(replies)
            return cache

        self.mutate = save_first
        replay23.controls(self.rows)
        with self.assertRaisesRegex(ValueError, "mismatched"):
            replay23.controls(self.rows)

    def test_changed_adapter_and_vote_source_fail_closed(self):
        original = replay23.snapshot.digest
        for source in (replay23.snapshot.SUITE, replay23.replay22.BRIDGE):
            def changed(path):
                return "0" * 64 if path == replay23.ROOT / source else original(path)
            with patch.object(replay23.snapshot, "digest", changed), self.assertRaises(ValueError):
                replay23.controls(self.rows)
        self.run.assert_not_called()

    def test_missing_vote_report(self):
        with patch.object(replay23.subprocess, "check_output", return_value=""):
            with self.assertRaisesRegex(ValueError, "expected one synthetic report"):
                replay23.votes()
