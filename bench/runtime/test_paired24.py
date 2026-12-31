"""Offline controls for the v0.24 gate. Synthetic values, no timed operations."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import paired24 as p


def campaign():
    sources = p.harness()
    m = dict(schema=1, run_id="offline", target=p.TARGET, machine=dict(arch="arm64", os="macOS test"),
             revisions=p.REVISIONS.copy(),
             plan=p.PLAN.copy(), fixture=p.FIXTURE.copy(), response_sha256=p.RESPONSES.copy(),
             commits=dict(baseline=p.STABLE, candidate="c" * 40), harness=sources, binaries={},
             server_identity={}, builds={}, cli_compilers={})
    for i, arm in enumerate(p.ARMS):
        commit = m["commits"][arm]
        version = ("0.23.0", "0.24.0-rc.1")[i]
        banner = f"adler {version}\ncommit:   {commit[:12]}\ntarget:   {p.TARGET}\nfeatures: impersonate"
        m["binaries"][arm] = dict(version=banner, sha256=p.PUBLISHED if not i else "1" * 64)
        m["cli_compilers"][arm] = "f" * 40
        m["server_identity"][arm] = dict(version=version, commit=commit, target=p.TARGET, rustc="1.98.1",
                                        compiler="f" * 40, log_sha256=str(i + 2) * 64,
                                        harness={k: sources[k] for k in ("stage08.rs", "stage24.rs")})
        m["builds"][arm] = dict(sha256=str(i + 4) * 64, core_features=["impersonate"],
                                profile=dict(test=True, opt_level="3", debug_assertions=False))
    common = dict(isolated=True, samples=41, warmup=3, fixture=m["fixture"], machine=m["machine"],
                  complete=True, timeouts=0)
    reads = dict(common, binding=p.bind(m, "reads"), binaries=m["binaries"], rounds=[],
                 method=dict(inter_round_seconds=35, order=p.PLAN["read_order"], timeout_seconds=15),
                 response_sha256=p.RESPONSES.copy(), pauses_ns=[35_000_000_000] * 2)
    saves = dict(common, binding=p.bind(m, "saves"), builds=m["builds"], rounds=3, timeout_seconds=15,
                 method=dict(order=p.PLAN["save_order"]), features=["impersonate"],
                 reverse=False, same_build=False, production=False, runs=[])
    for n in range(1, 4):
        samples = {}
        for arm in p.ARMS:
            samples[arm] = {}
            for op in p.history08.OPERATIONS:
                samples[arm][op] = [dict(run=i, total_ns=100_000, total_ms=.1, started_ns=1, ended_ns=100_001,
                                         digest=p.RESPONSES[op.split("_")[1]],
                                         arm_order=p.history08.order(i + n - 2, p.ARMS).index(arm))
                                    for i in range(4, 45)]
            for mode in ("cold", "warm"):
                for files in (200, 201):
                    rows = []
                    for i in range(4, 45):
                        offset = i - 1 if mode == "cold" else 0
                        order = p.ARMS if (offset + n) % 2 else p.ARMS[::-1]
                        rows.append(dict(run=i, arm_order=order.index(arm), started_ns=100, ended_ns=500_000,
                                         monotonic_start_ns=100, monotonic_end_ns=500_000, pid=12,
                                         result_sha256=p.REVISIONS[str(files)], save_ns=90_000, prune_ns=10_000,
                                         direct_ns=100_000, direct_ms=.1, save_prune_ms=.1))
                    saves["runs"].append(dict(round=n, binary=arm, mode=mode, files=files, failure=None,
                                              samples=rows))
        reads["rounds"].append(dict(round=n, complete=True, failures=[], timeouts=0, samples=samples))
    production = dict(copy.deepcopy(saves), binding=p.bind(m, "production"), production=True)
    return m, reads, saves, production


class Paired24(unittest.TestCase):
    def test_threshold_before_rounding_and_separate_production(self):
        m, reads, saves, production = campaign()
        rows = reads["rounds"][0]["samples"]["candidate"]["cold_get"]
        for row in rows:
            row.update(total_ns=110_000, total_ms=.11, ended_ns=110_001)
        result = p.budget(m, reads, saves, production)
        for name, count in (("historical", 36), ("production", 24)):
            self.assertTrue(result[name]["within_budget"])
            self.assertEqual(len(result[name]["comparisons"]), count)
        for row in rows[-3:]:
            row.update(total_ns=110_001, total_ms=.110001, ended_ns=110_002)
        result = p.budget(m, reads, saves, production)
        self.assertTrue(result["production"]["within_budget"])
        self.assertEqual([r["missed"] for r in result["historical"]["comparisons"] if r["missed"]], [["p95"]])
        # One ns matters even at a scale where floating division rounds to 1.1.
        times = dict(baseline=[10**18] * 41, candidate=[11 * 10**17 + 1] * 41)
        self.assertEqual(p.compare(1, "test", times)["missed"], ["median", "p95"])

    def test_identity_schedule_and_parity_mutations(self):
        m, reads, saves, production = campaign()
        first = reads["rounds"][0]
        run = saves["runs"][0]
        sample = run["samples"][0]
        for obj, field, value in [
            (saves, "builds", None),
            (saves, "builds", dict.fromkeys(p.ARMS, saves["builds"]["baseline"])),
            (m["commits"], "candidate", "d" * 40),
            (m["server_identity"]["candidate"]["harness"], "stage24.rs", "0" * 64),
            (m["server_identity"]["candidate"], "rustc", "1.0.0"),
            (m["binaries"]["candidate"], "version", m["binaries"]["baseline"]["version"]),
            (reads["response_sha256"], "get", ""),
            (reads["method"], "inter_round_seconds", 0),
            (reads, "pauses_ns", [35_000_000_000, 0]),
            (reads, "fixture", dict(p.FIXTURE, files=199)),
            (production, "binding", p.bind(dict(m, run_id="other"), "production")),
            (saves, "runs", saves["runs"][:-1] + saves["runs"][:1]),
            (saves, "isolated", False), (saves, "timeouts", 1),
            (saves, "complete", False), (saves, "same_build", True),
            (production, "reverse", True), (production, "production", False),
            (first, "failures", ["parity"]), (run, "failure", {"timeout": True}),
            (first["samples"]["candidate"]["cold_get"][0], "digest", "0" * 64),
            (first["samples"]["candidate"]["cold_get"][0], "total_ms", float("nan")),
            (sample, "result_sha256", "b" * 64), (sample, "save_ns", float("inf")),
            (sample, "arm_order", 1 - sample["arm_order"]), (sample, "run", 5),
            (run, "samples", run["samples"][:-1]),
        ]:
            old = obj[field]
            try:
                obj[field] = value
                with self.subTest(field=field), self.assertRaises(ValueError):
                    p.budget(m, reads, saves, production)
            finally:
                obj[field] = old

    def test_receipts_require_postcheck_and_unchanged_raw_samples(self):
        m, reads, saves, production = campaign()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pin = root / "manifest.json"
            result = p.budget(m, reads, saves, production)
            for name, data in (("manifest", m), ("before", m), ("after", m), ("reads", reads),
                               ("saves", saves), ("production", production), ("budget", result)):
                p.history08.checkpoint(root / (name + ".json"), data)
            self.assertEqual(result, p.replay(pin, root))
            reads["rounds"][1]["samples"]["candidate"]["cold_get"][0]["pid"] = 12
            p.history08.checkpoint(root / "reads.json", reads)
            with self.assertRaisesRegex(ValueError, "altered"):
                p.replay(pin, root)
            p.history08.checkpoint(root / "after.json", dict(m, run_id="unreviewed"))
            with self.assertRaisesRegex(ValueError, "identity"):
                p.replay(pin, root)

    def test_failed_capture_keeps_partial_and_rechecks_artifacts(self):
        m, *_ = campaign()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pin = root / "manifest.json"
            pin.write_text(json.dumps(m))
            args = SimpleNamespace(output=root / "run", manifest=pin, isolated=True,
                                   previous=root, current=root)

            def interrupt(paths, tmp, opts, **kwargs):
                p.history08.checkpoint(opts.checkpoint, {"complete": False})
                raise KeyboardInterrupt

            with patch.object(p, "identify", return_value=m) as identity, \
                    patch.object(p.history08, "compare", interrupt), self.assertRaises(KeyboardInterrupt):
                p.run(args)
            self.assertEqual(identity.call_count, 2)
            self.assertFalse(p.read(args.checkpoint)["complete"])
            self.assertFalse((args.output / "budget.json").exists())
