"""Synthetic repeatability controls. No real clock, server or network."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from history08 import checkpoint
import paired24 as paired
from test_balance24 import worker
from test_paired24 import campaign
import warm24


class Warm(unittest.TestCase):
    def setUp(self):
        self.pin, *_ = campaign()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.paths = {arm: Path(arm) for arm in paired.ARMS}

    def test_drift_includes_center_and_preserves_order(self):
        samples = [dict(direct_ns=n) for n in range(1, 42)]
        self.assertEqual(warm24.drift(samples), dict(first10_ns=5.5, middle21_ns=21, last10_ns=36.5,
                                                    change_percent=563.6364))
        samples.reverse()
        self.assertLess(warm24.drift(samples)["change_percent"], 0)
        with self.assertRaisesRegex(ValueError, "drift window"):
            warm24.drift(samples[1:])

    def test_balanced_halves_and_identical_process_positions(self):
        blocks = list(warm24.schedule())
        self.assertEqual(len(blocks), 96)
        for i in range(0, len(blocks), 8):
            group = blocks[i:i+8]
            self.assertEqual([s["replicate"] for s in group], list(range(1, 9)))
            self.assertEqual([s["reverse"] for s in group], [False, True, True, False] * 2)
        # A changed process affects one comparison. Every change stays visible.
        pairs = [dict(baseline=dict(direct_ns=dict(median=10)), candidate=dict(direct_ns=dict(median=n)))
                 for n in (10, 10, 10, 30, 11, 11, 11, 11)]
        result = warm24.repeatability(pairs, "median")
        self.assertEqual(result["single_percent"], [0, 0, 0, 200, 10, 10, 10, 10])
        self.assertEqual(result["single_gap_pp"], [10, 10, 10, 190])
        self.assertEqual(result["half_gap_pp"], 10)

    def test_collection_replay_and_substitution(self):
        with patch.object(warm24.balance24, "verify_servers") as verify, \
             patch.object(warm24.save24.save08, "invoke", side_effect=worker) as invoke:
            warm24.collect(self.root, self.pin, self.paths)
        self.assertEqual(verify.call_count, 2)
        self.assertEqual(invoke.call_count, 192)
        self.assertEqual([c.args[0].name for c in invoke.call_args_list[:4]],
                         ["baseline", "candidate", "candidate", "baseline"])
        self.assertEqual({c.args[0].name for c in invoke.call_args_list[16:32]}, {"candidate"})
        report = warm24.replay(self.root, self.pin)
        self.assertTrue(report["diagnostic"])
        self.assertEqual(len(report["groups"]), 12)
        self.assertTrue(all(len(g["pairs"]) == 8 for g in report["groups"]))
        self.assertFalse((self.root / "budget.json").exists())
        path = self.root / "pair-01.json"
        data = paired.read(path)
        for obj, key, value, error in [
            (data["spec"], "replicate", 1, "substituted"),
            (data["runs"][0]["samples"][0], "pid", 1, "process changed"),
            (data["runs"][0]["samples"][0], "direct_ns", 32, "altered diagnostic"),
        ]:
            prior = obj[key]
            obj[key] = value
            checkpoint(path, data)
            with self.assertRaisesRegex(ValueError, error):
                warm24.replay(self.root, self.pin)
            obj[key] = prior

    def test_timeout_keeps_failed_attempt(self):
        with patch.object(warm24.balance24, "verify_servers"), \
             patch.object(warm24.save24.save08, "invoke", return_value=("", -9, True, 0)):
            with self.assertRaisesRegex(ValueError, "failed"):
                warm24.collect(self.root, self.pin, self.paths)
        block = paired.read(self.root / "pair-00.json")
        self.assertFalse(block["complete"])
        self.assertTrue(block["runs"][0]["failure"]["timeout"])
        self.assertFalse((self.root / "diagnostic.json").exists())
