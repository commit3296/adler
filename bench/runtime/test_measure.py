"""Local unit tests for fixture integrity, sampling and process accounting."""

import json
from pathlib import Path
import signal
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import measure


BUILD = {"version": "adler 0.18.0\ntarget: x86_64-unknown-linux-gnu\nfeatures: <default>"}


def metrics(n=1):
    return {"startup_ms": n, "cpu_ms": n, "shutdown_ms": n, "peak_rss_bytes": n}


class MeasureTests(unittest.TestCase):
    def test_nearest_rank_and_even_median(self):
        rows = [metrics(n) for n in range(20, 0, -1)]
        self.assertEqual(measure.summarize(rows)["cpu_ms"], {"median": 10.5, "p95": 19, "max": 20})
        rows.append(metrics(21))
        self.assertEqual(measure.summarize(rows)["cpu_ms"], {"median": 11, "p95": 20, "max": 21})

    def test_incomplete_or_invalid_samples_fail(self):
        for bad in ([], [{}], [metrics(), {**metrics(), "history_ms": 1}],
                    [metrics(-1)], [metrics(0)], [metrics(float("inf"))],
                    [metrics(float("nan"))], [metrics(True)]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                measure.summarize(bad)

    def test_fixture_reproducible_and_sensitive_to_content_and_name(self):
        with tempfile.TemporaryDirectory() as root:
            left, right = Path(root) / "left", Path(root) / "right"
            original = measure.write_fixture(left, 2)
            self.assertEqual(original, measure.write_fixture(right, 2))
            self.assertEqual(original["files"], 2)
            self.assertEqual(original["outcomes_per_file"], 32)
            path = next(left.iterdir())
            self.assertEqual(len(json.loads(path.read_bytes())["outcomes"]), 32)
            path.rename(left / "other.json")
            self.assertNotEqual(measure.fingerprint(left)["fixture_sha256"], original["fixture_sha256"])
            next(right.iterdir()).write_bytes(b"{}")
            self.assertNotEqual(measure.fingerprint(right)["fixture_sha256"], original["fixture_sha256"])

    def test_history_requires_order_identity_and_success(self):
        rows = [{"scan_id": f"{i:012}", "username": "fixture", "status": "finished",
                 "started_at_ms": 1700000000000 + i, "site_count": 32,
                 "summary": {"found": 32, "not_found": 0, "uncertain": 0}} for i in (1, 0)]
        measure.check_history(rows, 2)
        for bad in (rows[:1], rows[::-1], rows[:1] * 2, [dict(rows[0], summary={}), rows[1]],
                    [dict(rows[0], status="running"), rows[1]]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                measure.check_history(bad, 2)

    @patch.object(measure, "get")
    def test_health_must_match_binary_and_be_ready(self, get):
        server = Mock()
        server.poll.return_value = None
        get.side_effect = [ConnectionRefusedError(), TimeoutError(), b'{"ok":true,"version":"1"}']
        measure.ready(server, 12345, "1")
        self.assertEqual(get.call_count, 3)
        get.side_effect = None
        for data in (b'{"ok":false,"version":"1"}', b'{"ok":true,"version":"2"}'):
            get.return_value = data
            with self.assertRaises(ValueError):
                measure.ready(server, 12345, "1")
        server.poll.return_value = 1
        with self.assertRaises(RuntimeError):
            measure.ready(server, 12345, "1")

    def test_rss_units(self):
        self.assertEqual(measure.rss_bytes(42, "Darwin"), 42)
        self.assertEqual(measure.rss_bytes(42, "Linux"), 42 * 1024)
        with self.assertRaises(ValueError):
            measure.rss_bytes(42, "unknown")

    @patch.object(measure.os, "kill")
    @patch.object(measure.os, "wait4")
    def test_wait4_accounts_for_specific_child_and_rejects_nonzero_exit(self, wait4, kill):
        server = Mock(pid=123)
        server.poll.return_value = None
        usage = SimpleNamespace(ru_utime=0.125, ru_stime=0.25, ru_maxrss=42)
        wait4.return_value = (123, 0, usage)
        self.assertEqual(measure.shutdown(server)["cpu_ms"], 375)
        wait4.assert_called_once_with(123, 0)
        kill.assert_called_once_with(123, signal.SIGTERM)
        wait4.return_value = (123, 256, usage)
        with self.assertRaisesRegex(RuntimeError, "unclean"):
            measure.shutdown(server)

    @patch.object(measure, "machine", return_value={})
    @patch.object(measure, "identify", return_value=BUILD)
    def test_order_warmup_and_sample_count(self, _identify, _machine):
        order = []

        def fake(binary, version, directory, count, env):
            order.append(binary)
            return metrics(len(order))

        paths = dict(zip(measure.RUNS, ("a", "b")))
        with tempfile.TemporaryDirectory() as root, patch.object(measure, "sample", fake):
            data = measure.compare(paths, "release", 2, 1, Path(root))
        self.assertEqual(order, list("baabba") * 2)
        first = data["workloads"]["idle"]["baseline"]
        self.assertEqual(len(first["samples"]), 2)
        self.assertEqual(first["summary"]["cpu_ms"]["median"], 4.5)
        self.assertEqual(len(data["workloads"]["history"]["candidate"]["samples"]), 2)

    @patch.object(measure, "machine", return_value={})
    @patch.object(measure, "identify", return_value=BUILD)
    def test_mutating_child_invalidates_measurement(self, _identify, _machine):
        def mutate(binary, version, directory, count, env):
            (directory / "new.json").write_bytes(b"{}")
            return metrics()

        with tempfile.TemporaryDirectory() as root, patch.object(measure, "sample", mutate):
            with self.assertRaisesRegex(ValueError, "fixture changed"):
                measure.compare(dict.fromkeys(measure.RUNS), "release", 1, 0, Path(root))

    def test_requires_matching_known_target_and_features(self):
        version = BUILD["version"]
        measure.check_compatible({"baseline": BUILD, "candidate": {"version": version.replace("18", "19")}})
        for value in (version.replace("x86_64", "aarch64"), version.replace("<default>", "impersonate"),
                      version.replace("x86_64-unknown-linux-gnu", "<unknown>"),
                      version + "\nfeatures: <default>", "adler 0.18.0"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                measure.check_compatible({"baseline": BUILD, "candidate": {"version": value}})

    @patch.object(measure, "machine", return_value={})
    @patch.object(measure, "identify", side_effect=[BUILD, BUILD, {**BUILD, "sha256": "changed"}])
    @patch.object(measure, "sample", return_value=metrics())
    def test_changed_binary_invalidates_measurement(self, _sample, _identify, _machine):
        with tempfile.TemporaryDirectory() as root, self.assertRaisesRegex(ValueError, "binary changed"):
            measure.compare(dict.fromkeys(measure.RUNS), "release", 1, 0, Path(root))

    def test_invalid_cli_counts_rejected_before_running(self):
        for samples, warmup in ((0, 0), (-1, 0), (1, -1)):
            with self.assertRaises(ValueError):
                measure.compare({}, "release", samples, warmup, None)
