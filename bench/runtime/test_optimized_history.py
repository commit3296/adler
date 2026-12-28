"""Validate archived optimization evidence without running timed workloads."""
import json
from pathlib import Path
import unittest

import budget08
import history08

ROOT = Path(__file__).resolve().parents[2] / "docs/evidence/v0.21.0"


def load(name):
    return json.loads((ROOT / "history-optimization" / (name + ".json")).read_bytes())


class OptimizationTests(unittest.TestCase):
    def test_same_reference_binaries_and_observations(self):
        original = json.loads((ROOT / "stage08/reads.json").read_bytes())
        measured = load("reads")
        for variant in ("v19", "v20", "before"):
            old = "candidate" if variant == "before" else variant
            self.assertEqual(measured["binaries"][variant], original["binaries"][old])
        self.assertEqual(measured["fixture"], original["fixture"])
        self.assertEqual(measured["response_sha256"], {
            "list": "8f66ef091bcd928b0758a16df2480d636c1ec43b61129d971ce547b1adc6b450",
            "get": "327e86b1f81ff62a2f0d72f468504cc0629f000b4ccf87135925e37f06931a9b",
        })
        for r in measured["rounds"]:
            self.assertFalse(any(f["phase"] in ("validation", "parity") for f in r["failures"]))
            for variant in ("before", "candidate"):
                for series in r["samples"][variant].values():
                    for row in series:
                        self.assertLessEqual(row["connect_ms"], row["headers_ms"])

    def test_serial_profile(self):
        data = load("phases")
        self.assertEqual(data["fixture_sha256"], history08.DIGEST)
        self.assertEqual((data["workers"], data["warmup"], data["samples"]), (1, 3, 41))
        for name, timing in data["phases"].items():
            values = budget08.stats(data["samples_ns"], name)
            self.assertEqual(timing, dict(median_ns=values["median"], p95_ns=values["p95"]))

    def test_paired_budget(self):
        result = budget08.compare(load("reads"), load("saves"))
        self.assertEqual(result, load("budget"))
        self.assertIn("shared_host", result["blockers"])

    def test_persistent_connection_receipt(self):
        steady = load("steady")
        self.assertTrue(steady["complete"])
        reads = load("reads")
        self.assertEqual(steady["response_sha256"], reads["response_sha256"])
        self.assertEqual(steady["fixture"], reads["fixture"])
        self.assertEqual(steady["machine"], reads["machine"])
        self.assertEqual([r["round"] for r in steady["rounds"]], [1, 2, 3])
        for r in steady["rounds"]:
            self.assertEqual(len(r["samples"]), 164)
            for arm in ("before", "candidate"):
                self.assertEqual(steady["binaries"][arm], reads["binaries"][arm])
                for route in ("list", "get"):
                    rows = [s for s in r["samples"]
                            if s["variant"] == arm and s["operation"] == route]
                    self.assertEqual([s["run"] for s in rows], list(range(4, 45)))
                    self.assertTrue(all(s["ns"] > 0 for s in rows))
