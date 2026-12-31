"""Deterministic tests of phase receipts and split production checkpoints."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

import save24


def output(count):
    return "".join(
        f"SAVE24 {i} save\nSAVE24 {i} prune\nSAVE24 {i} direct\nSAVE24 {i} verify\n"
        f"SAVE24 {i} ok 11 22 33 {100*i} {100*i+76} 76 412 {'c'*64}\n"
        for i in range(1, count + 1))


def worker(_binary, _source, _files, repeats, _timeout, **_kwargs):
    return output(repeats), 0, False, 4096


def build(path):
    return dict(sha256=path.name, core_features=["impersonate"], profile=dict(test=True))


class SaveTests(unittest.TestCase):
    def setUp(self):
        self.args = SimpleNamespace(baseline=Path("baseline"), candidate=Path("candidate"),
                                    samples=2, warmup=1, rounds=1, timeout=15, isolated=True)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "source"
        self.enterContext(patch.object(save24.save08, "build_info", side_effect=build))
        self.enterContext(patch.object(save24.measure, "machine", return_value={"os": "fixture"}))

    def test_preserve_raw_phases_and_monotonic_duration(self):
        rows, phase = save24.parse(output(2), 2, 1, -90)
        self.assertEqual(phase, "cleanup")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], dict(save_ns=11, prune_ns=22, direct_ns=33, save_prune_ms=33/1e6,
                                       direct_ms=33/1e6, pid=412, arm_order=1, result_sha256="c"*64,
                                       started_ns=100, ended_ns=176, monotonic_start_ns=10,
                                       monotonic_end_ns=86))

    def test_invalid_progress_or_sample_cannot_finish(self):
        valid = output(1)
        for broken in (valid+valid, valid.replace("11 22", "0 22"), valid.replace("176", "99"),
                       valid.replace("76 412", "65 412"), valid.replace(" 412 ", " 0 "),
                       valid.replace("c"*64, "c"*63), valid.replace("prune", "save"),
                       valid.replace("SAVE24 1 direct\n", ""), valid.replace("ok 11", "ok -5")):
            with self.subTest(broken=broken):
                self.assertIn(save24.parse(broken, 1, 0, 0)[1], ("protocol", "validation"))

    def test_partial_warm_failure_writes_incomplete_checkpoint(self):
        records = []
        partial = output(2) + "SAVE24 3 save\nSAVE24 3 prune\n"
        calls = [(output(1), 0, False, 512)] * 6 + [(partial, -9, True, 1024)]
        with patch.object(save24.save08, "invoke", side_effect=calls):
            result = save24.measure_all(self.args, self.source, production=True,
                                        checkpoint=lambda record: records.append(deepcopy(record)))
        self.assertEqual([len(r["runs"]) for r in records], [2, 2, 2, 4])
        self.assertEqual([len(r["runs"][0]["samples"]) for r in records], [0, 1, 2, 2])
        self.assertFalse(records[-1]["complete"])
        self.assertEqual(result["timeouts"], 1)
        failed = result["runs"][2]
        self.assertEqual(failed["failure"], dict(operation="prune", run=3, timeout=True, status=-9))
        self.assertEqual([s["run"] for s in failed["samples"]], [2])

    def test_cold_and_warm_reversed_diagnostic(self):
        with patch.object(save24.save08, "invoke", side_effect=worker) as invoke:
            result = save24.measure_all(self.args, self.source, production=True, reverse=True)
        self.assertTrue(result["complete"] and result["production"] and result["reverse"])
        self.assertEqual(len(result["runs"]), 8)
        self.assertEqual(invoke.call_count, 16)
        self.assertTrue(all(c.kwargs["production"] and c.kwargs["test"] == save24.TEST
                            for c in invoke.call_args_list))
        self.assertEqual([c.args[0].name for c in invoke.call_args_list[:4]],
                         ["candidate", "baseline", "baseline", "candidate"])
        self.assertEqual([s["arm_order"] for s in result["runs"][0]["samples"]], [0, 1])
        self.assertEqual([s["arm_order"] for s in result["runs"][2]["samples"]], [1, 1])

    def test_same_build_requires_explicit_diagnosis(self):
        with self.assertRaises(ValueError):
            save24.measure_all(self.args, self.source, same_build=True)
        self.args.baseline = self.args.candidate
        with self.assertRaises(ValueError):
            save24.measure_all(self.args, self.source)
        with patch.object(save24.save08, "invoke", side_effect=worker):
            result = save24.measure_all(self.args, self.source, same_build=True)
        self.assertTrue(result["complete"] and result["same_build"])
        self.assertFalse(result["production"])


if __name__ == "__main__":
    unittest.main()
