"""Offline controls for diagnostic checkpoint storage."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

import history08
import paired24
from test_paired24 import campaign
import trial24


class Trial24(unittest.TestCase):
    def test_diagnostic_receipt_replays_only_in_trial(self):
        original = paired24.harness()
        writer = history08.checkpoint
        with tempfile.TemporaryDirectory() as dirname:
            directory = Path(dirname)
            pin = directory / "manifest.json"
            with trial24.diagnostic():
                m, reads, saves, production = campaign()
                self.assertEqual({k: m["harness"][k] for k in original}, original)
                self.assertEqual(set(m["harness"]) - original.keys(), {"trial24.py", "telemetry24.py"})
                expected = paired24.budget(m, reads, saves, production)
                for name, value in (("manifest", m), ("before", m), ("after", m), ("reads", reads),
                                    ("saves", saves), ("production", production), ("budget", expected)):
                    history08.checkpoint(directory / (name + ".json"), value)
                self.assertEqual(paired24.replay(pin, directory), expected)
                saves["runs"][0]["samples"][0]["pid"] += 1
                history08.checkpoint(directory / "saves.json", saves)
                with self.assertRaisesRegex(ValueError, "altered"):
                    paired24.replay(pin, directory)
            self.assertIs(history08.checkpoint, writer)
            self.assertEqual(paired24.harness(), original)
            with self.assertRaisesRegex(ValueError, "changed harness"):
                paired24.replay(pin, directory)

    def test_latest_partial_retains_every_row_until_completion_or_failure(self):
        _, reads, saves, production = campaign()
        with tempfile.TemporaryDirectory() as dirname, trial24.diagnostic():
            for name, series in (("reads", reads), ("saves", saves), ("production", production)):
                path = Path(dirname) / (name + ".json")
                pending = path.with_suffix(".pending.json")
                key, tail = ("rounds", 1) if name == "reads" else ("runs", 2)
                partial = copy.deepcopy(series)
                partial["complete"] = False
                if key == "rounds":
                    partial[key][-1]["complete"] = False
                history08.checkpoint(path, partial)
                base = path.read_bytes()
                partial[key][-1]["observation"] = 42
                history08.checkpoint(path, partial)
                self.assertEqual(path.read_bytes(), base)
                last = paired24.read(pending)
                prefix = last.pop("prefix_count")
                self.assertEqual(prefix, len(series[key]) - tail)
                last[key] = json.loads(base)[key][:prefix] + last[key]
                self.assertEqual(last, partial)
                self.assertLess(pending.stat().st_size, len(base))
                if key == "rounds":
                    partial[key][-1]["failures"].append("timeout")
                else:
                    partial[key][-1].update(summary={}, failure={"timeout": True})
                history08.checkpoint(path, partial)
                self.assertFalse(pending.exists())
                self.assertEqual(paired24.read(path), partial)
                history08.checkpoint(path, series)
                self.assertEqual(paired24.read(path), series)

    def test_byte_model_counts_checkpoints_including_warmups(self):
        import checkpoint_bytes24 as model

        # Model with just one empty JSON object (two bytes) per measured
        # iteration. Actual campaigns have more arms and operations.
        rows = [{}] * 41
        arm = {"cold_list": rows, "warm_list": rows, "cold_get": rows, "warm_get": rows}
        read = {"samples": {"baseline": arm}}
        save = {"mode": "cold", "samples": rows}
        warm = dict(save, mode="warm")
        # In round two, 87 out of the 88 writes omit the completed round.
        before, after = model.reads_bytes({"rounds": [read, read]})
        self.assertEqual(before - after, 87 * 4 * 41 * 2)
        # The second cold pair omits two completed pairs 43 times.
        before, after = model.saves_bytes({"runs": [save, save, warm, warm, save, save]})
        self.assertEqual(before - after, 43 * 4 * 41 * 2)
