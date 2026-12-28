"""Exercise the stage 08 supervisor without timing thresholds or network access."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import save08 as lab


def output(count, model=2):
    return "test history_bench::stage08::retention_sample ... " + "".join(
        f"SAVE08 {i} save\nSAVE08 {i} prune\nSAVE08 {i} direct\nSAVE08 {i} verify\n"
        f"SAVE08 {i} ok 120 45 30 {model}\n" for i in range(1, count + 1))


def invoke(binary, _source, _files, repeats, _timeout):
    return output(repeats, lab.MODELS[binary]), 0, False, 1024


class SaveTests(unittest.TestCase):
    def test_progress_rejects_duplicate_missing_invalid_or_different_model(self):
        data = output(2)
        for invalid in (data + data, data.replace("SAVE08 1 direct\n", ""),
                        data.replace("120", "0"), data.replace("120", "?"), output(2, 3)):
            with self.subTest(invalid=invalid):
                self.assertIn(lab.parse(invalid, 2, 2)[1], ("protocol", "validation"))

    def test_cold_alternates_and_warm_reuses_process(self):
        for mode, expected in (("cold", 10), ("warm", 2)):
            with patch.object(lab, "invoke", side_effect=invoke) as worker:
                runs = lab.run_pair({k: k for k in lab.MODELS}, None, 1, mode, 200, 3, 2, 10)
                self.assertEqual(worker.call_count, expected)
                if mode == "cold":
                    self.assertEqual([c.args[0] for c in worker.call_args_list[:4]],
                                     ["baseline", "candidate", "candidate", "baseline"])
            for run in runs:
                self.assertIsNone(run["failure"])
                self.assertEqual([row["run"] for row in run["samples"]], [3, 4, 5])
                self.assertEqual(run["peak_rss_bytes"], 1024)
                self.assertEqual(run["summary"]["save_prune_ms"]["median"], 165 / 1e6)

    def test_partial_timeout_preserves_warm_samples_after_warmup(self):
        partial = output(5) + "SAVE08 6 save\nSAVE08 6 prune\n"
        with patch.object(lab, "invoke", return_value=(partial, -9, True, 4096)):
            runs = lab.run_pair(lab.MODELS, None, 3, "warm", 201, 41, 3, 1)
        self.assertEqual(runs[0]["failure"], dict(operation="prune", run=6, timeout=True, status=-9))
        self.assertEqual([r["run"] for r in runs[0]["samples"]], [4, 5])
        self.assertEqual(runs[0]["peak_rss_bytes"], 4096)
        self.assertEqual(runs[1]["samples"], [])

    def test_read_failure_is_never_counted(self):
        failed = output(1).partition("SAVE08 1 verify")[0]
        with patch.object(lab, "invoke", return_value=(failed, 101, False, 4096)):
            runs = lab.run_pair(lab.MODELS, None, 1, "cold", 201, 41, 0, 1)
        self.assertEqual(runs[0]["failure"], dict(operation="direct", run=1, timeout=False, status=101))
        self.assertEqual(runs[0]["summary"], {})

    def test_partial_cold_pair_keeps_both_arms(self):
        finished = [(output(1, model), 0, False, 512) for model in (2, 3, 3)]
        failed = ("SAVE08 1 save\n", -9, True, 1024)
        with patch.object(lab, "invoke", side_effect=[*finished, failed]):
            runs = lab.run_pair(lab.MODELS, None, 1, "cold", 200, 41, 0, 1)
        self.assertEqual(runs[0]["failure"], dict(operation="save", run=2, timeout=True, status=-9))
        self.assertEqual([len(run["samples"]) for run in runs], [1, 2])
        self.assertEqual(runs[0]["peak_rss_bytes"], 1024)

    def test_reject_unoptimized_or_unmatched_features(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "binary"
            path.write_bytes(b"fixture")
            log = Path(root) / "binary.log"
            for opt, features in (("0", ["impersonate"]), ("3", []), ("3", ["impersonate"])):
                events = [dict(reason="compiler-artifact", target=dict(name="adler_core"),
                               features=features),
                          dict(reason="compiler-artifact", target=dict(name="adler_server"),
                               executable=str(path), profile=dict(opt_level=opt, test=True))]
                log.write_text("".join(json.dumps(e) + "\n" for e in events))
                if features and opt == "3":
                    self.assertEqual(lab.build_info(path)["core_features"], features)
                else:
                    with self.assertRaises(ValueError):
                        lab.build_info(path)
