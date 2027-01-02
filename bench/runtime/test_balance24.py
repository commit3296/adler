"""Synthetic crossover controls. No timing or real server required."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import balance24 as balance
from history08 import checkpoint
import paired24 as paired
from test_paired24 import campaign


def worker(path, source, files, repeats, timeout, **kwargs):
    assert files == 200 and repeats in (1, 44) and timeout == 15
    return "".join(
        f"SAVE24 {i} save\nSAVE24 {i} prune\nSAVE24 {i} direct\nSAVE24 {i} verify\n"
        f"SAVE24 {i} ok 11 22 33 {100*i} {100*i+76} 76 412 {paired.REVISIONS['200']}\n"
        for i in range(1, repeats + 1)), 0, False, 4096


class Balance(unittest.TestCase):
    def setUp(self):
        self.pin, _, saves, _ = campaign()
        self.runs = [r for r in saves["runs"] if r["round"] == 1 and r["files"] == 200]
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.paths = {arm: Path(arm) for arm in paired.ARMS}

    def test_positions_separate_order_cost_from_binary_cost(self):
        import copy
        for mode in ("cold", "warm"):
            forward = [r for r in self.runs if r["mode"] == mode]
            reverse = copy.deepcopy(forward)
            for flipped, pair in enumerate((forward, reverse)):
                for run in pair:
                    for row in run["samples"]:
                        row["arm_order"] ^= flipped
                        row["direct_ns"] = 100000 + 20000 * row["arm_order"]
                balance.check_pair(dict(round=1, mode=mode, reverse=bool(flipped)), pair)
            result = balance.contrasts(forward, reverse, "direct")
            for slot in ("first", "second"):
                self.assertEqual(result[slot]["change_percent"], dict(median=0.0, p95=0.0))
            for arm in paired.ARMS:
                self.assertEqual(result[arm + "_second_vs_first"]["change_percent"]["median"], 20)
            if mode == "warm":
                self.assertEqual(result["forward"]["missed"], ["median", "p95"])
                self.assertEqual(result["reverse"]["missed"], [])

    def test_full_replay_and_same_binary_control(self):
        with patch.object(balance, "verify_servers") as verify, \
             patch.object(balance.save08, "invoke", side_effect=worker) as invoke:
            balance.collect(self.root, self.pin, self.paths)
        self.assertEqual(verify.call_count, 2)
        self.assertEqual(invoke.call_count, 24 * (88 + 2))
        self.assertEqual([c.args[0].name for c in invoke.call_args_list[:2]], list(paired.ARMS))
        self.assertEqual([c.args[0].name for c in invoke.call_args_list[88:90]], list(reversed(paired.ARMS)))
        self.assertEqual({c.args[0].name for c in invoke.call_args_list[176:352]}, {"candidate"})
        report = balance.summarize(self.root, self.pin)
        self.assertEqual(paired.read(self.root / "diagnostic.json"), report)
        self.assertTrue(report["diagnostic"])
        self.assertEqual(len(report["pairs"]), 24)
        self.assertEqual(len(report["receipts"]), 48)
        self.assertFalse((self.root / "budget.json").exists())
        path = self.root / "pair-01.json"
        data = paired.read(path)
        data["runs"][0]["samples"][0]["arm_order"] ^= 1
        checkpoint(path, data)
        with self.assertRaisesRegex(ValueError, "wrong order"):
            balance.summarize(self.root, self.pin)

    def test_child_timeout_preserves_failure_without_report(self):
        with patch.object(balance, "verify_servers"), \
             patch.object(balance.save08, "invoke", return_value=("", -9, True, 0)):
            with self.assertRaisesRegex(ValueError, "failed"):
                balance.collect(self.root, self.pin, self.paths)
        result = paired.read(self.root / "pair-00.json")
        self.assertFalse(result["complete"])
        self.assertTrue(result["runs"][0]["failure"]["timeout"])
        self.assertFalse((self.root / "diagnostic.json").exists())
