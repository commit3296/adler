"""Deterministic stage 08 controls. No timing threshold on CI."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import history08 as h


def builds():
    return {k: {"sha256": k,
                "version": f"adler {version}\ntarget: example-linux\nfeatures: impersonate"}
            for k, version in zip(h.VARIANTS, ("0.19.0", "0.20.0", "0.20.0"), strict=True)}


def sample(n):
    return dict(total_ms=n, headers_ms=n - .1, body_ms=.1, peak_rss_bytes=500, bytes=1)


class HistoryTests(unittest.TestCase):
    def test_paired_rounds_pause_only_between_complete_blocks(self):
        calls = []

        def trial(binary, version, directory, env, route, state, completed, *, ports):
            calls.append(binary)
            for mode in ("cold_", "warm_"):
                completed[mode + route] = dict(sample(1), digest=route)

        paths = {"baseline": "v19", "candidate": "v20"}
        args = SimpleNamespace(rounds=3, samples=1, warmup=1, isolated=False, checkpoint=None)
        with tempfile.TemporaryDirectory() as tmp, patch.object(h, "trial", trial), \
             patch.object(h.time, "sleep", side_effect=calls.append), \
             patch.object(h.measure, "machine", return_value={}), \
             patch.object(h.measure, "identify", side_effect=lambda k, env: builds()[k]):
            result = h.compare(paths, Path(tmp), args, validate=lambda _: None)
        self.assertTrue(result["complete"])
        self.assertEqual([i for i, item in enumerate(calls) if item == 35], [8, 17])
        self.assertEqual(calls.count("v19"), 12)
        self.assertEqual(calls.count("v20"), 12)

    def test_listener_skips_only_busy_ports_before_spawn(self):
        with patch.object(h.socket, "socket") as socket:
            sock = socket.return_value.__enter__.return_value
            sock.bind.side_effect = [OSError(h.errno.EADDRINUSE, "busy"), None, PermissionError()]
            sock.getsockname.return_value = ("127.0.0.1", 10001)
            pool = iter(range(10000, 10004))
            self.assertEqual(h.listener_port(pool), 10001)
            with self.assertRaises(PermissionError):
                h.listener_port(pool)
            self.assertEqual(next(pool), 10003)
            with self.assertRaises(OSError):
                h.listener_port(pool)

    def test_compatibility(self):
        h.check_builds(builds())
        for name in h.VARIANTS:
            for key, value in [("example-linux", "other-os"), ("impersonate", "default"),
                               ("features:", "disabled:")]:
                data = builds()
                data[name]["version"] = data[name]["version"].replace(key, value)
                with self.subTest(name=name, key=key), self.assertRaises(ValueError):
                    h.check_builds(data)
        data = builds()
        data["candidate"] = data["v20"]
        with self.assertRaises(ValueError):
            h.check_builds(data)

    def test_wrong_order_missing_data_and_changed_verdict_rejected(self):
        data = dict(h.measure.record(h.FILES - 1), status="finished")
        h.check_response("get", data)
        data["outcomes"][0]["kind"] = "uncertain"
        with self.assertRaises(ValueError):
            h.check_response("get", data)
        with self.assertRaises(ValueError):
            h.check_response("get", {})
        with self.assertRaises(ValueError):
            h.check_response("list", [])

    def test_nearest_rank_and_order(self):
        self.assertEqual(h.summarize([sample(i) for i in range(1, 42)])["total_ms"],
                         {"count": 41, "median": 21, "p95": 39, "max": 41})
        self.assertEqual(len({h.order(i) for i in range(6)}), 6)
        self.assertTrue(all(h.order(i)[0] != h.order(i + 1)[0] for i in range(6)))
        self.assertEqual(h.summarize([]), {"count": 0})

    def simulate(self, failure):
        def trial(binary, version, directory, env, route, state, completed):
            completed["cold_" + route] = sample(state["run"])
            if route == "list" and binary == "v20" and state["run"] == failure:
                state.update(operation="warm_list", phase="body")
                del completed["cold_list"]["peak_rss_bytes"]
                raise TimeoutError("body timed out")
            completed["warm_" + route] = sample(state["run"])

        with tempfile.TemporaryDirectory() as tmp, patch.object(h, "trial", trial), \
             patch.object(h.measure, "machine", return_value={}), \
             patch.object(h.measure, "identify", side_effect=lambda k, env: builds()[k]):
            args = SimpleNamespace(rounds=1, samples=3, warmup=1, isolated=False,
                                   checkpoint=Path(tmp) / "partial.json")
            result = h.compare({k: k for k in h.VARIANTS}, Path(tmp), args)
            partial = json.loads(args.checkpoint.read_text())
            self.assertEqual(partial["rounds"][0]["samples"], result["rounds"][0]["samples"])
            self.assertFalse(partial["complete"])
            return result

    def test_timeout_preserves_prior_reads_and_following_runs(self):
        result = self.simulate(failure=3)
        self.assertFalse(result["complete"])
        self.assertEqual(result["timeouts"], 1)
        entry, = result["rounds"]
        failure, = entry["failures"]
        self.assertGreaterEqual(failure.pop("trial_ms"), 0)
        self.assertEqual(failure, dict(operation="warm_list", phase="body", run=3, variant="v20",
                                       timeout=True, warmup=False, message="TimeoutError: body timed out"))
        summary = entry["summary"]["v20"]
        self.assertEqual(summary["cold_list"]["count"], 3)
        self.assertEqual(summary["cold_list"]["peak_rss_bytes"]["count"], 2)
        self.assertEqual(summary["warm_list"]["count"], 2)
        self.assertEqual([r["run"] for r in entry["samples"]["v20"]["warm_list"]], [2, 4])
        self.assertEqual(summary["warm_get"]["count"], 3)

    def test_warmup_failure_still_invalidates_round(self):
        result = self.simulate(failure=1)
        self.assertFalse(result["complete"])
        self.assertTrue(result["rounds"][0]["failures"][0]["warmup"])
        self.assertEqual(result["rounds"][0]["summary"]["v20"]["warm_list"]["count"], 3)

    def test_valid_round_omits_warmups(self):
        result = self.simulate(failure=None)
        self.assertTrue(result["complete"])
        for summaries in result["rounds"][0]["summary"].values():
            self.assertEqual(set(summaries), set(h.OPERATIONS))
            for summary in summaries.values():
                self.assertEqual(summary["total_ms"]["median"], 3)
                self.assertEqual(summary["count"], 3)

    def test_before_arm_is_distinct_and_balanced(self):
        binaries = builds()
        binaries["before"] = dict(binaries["candidate"], sha256="stage08")
        h.check_builds(binaries)
        orders = [h.order(i, tuple(binaries)) for i in range(8)]
        self.assertEqual(len(set(orders)), 8)
        for column in zip(*orders):
            for name in binaries:
                self.assertEqual(column.count(name), 2)
        binaries["before"]["sha256"] = binaries["candidate"]["sha256"]
        with self.assertRaisesRegex(ValueError, "distinct"):
            h.check_builds(binaries)

    def test_changed_projection_rejected_across_processes_and_modes(self):
        expected = {}
        reads = {"cold_list": {"digest": "original"}, "warm_list": {"digest": "original"}}
        h.verify_projection(expected, "list", reads)
        for op in reads:
            with self.assertRaisesRegex(ValueError, op):
                h.verify_projection(expected, "list", {**reads, op: {"digest": "changed"}})
