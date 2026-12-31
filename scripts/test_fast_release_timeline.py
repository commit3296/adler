import json
import unittest
from unittest.mock import patch

import fast_release_path as path
import fast_release_timeline as t

SHA = "a" * 40
START = "2026-12-31T12:00:00Z"
END = "2026-12-31T12:01:00Z"


class TimelineTests(unittest.TestCase):
    def test_five_observed_intervals(self):
        rows = t.historical(json.loads(t.SNAPSHOT.read_bytes()))
        self.assertEqual([2446, 3290, 13673, 3768, 6049], [r["observed_seconds"] for r in rows])
        self.assertTrue(all(r["full_cycle_seconds"] is None for r in rows))

    def test_reject_incomplete_or_reversed(self):
        for value in (None, "", "2026-12-31T12:00:00"):
            with self.assertRaises(ValueError):
                t.seconds(START, value)
        with self.assertRaises(ValueError):
            t.seconds(END, START)
        with self.assertRaises(ValueError):
            t.finished({"head_sha": "b" * 40}, SHA)
        with self.assertRaises(ValueError):
            t.finished(dict(head_sha=SHA, status="queued"), SHA)

    def test_retained_job_is_not_new_work(self):
        prior = {}
        job = dict(id=101, head_sha=SHA, name="Intel", run_id=1, run_attempt=1, created_at=START,
                   started_at=START, completed_at=END, conclusion="success", labels=["macos"],
                   runner_name="host", steps=[], status="completed")
        first = t.job_record(job, 1, 1, SHA, prior)
        repeat = t.job_record(dict(job, run_attempt=2, id=202, created_at=END), 1, 2, SHA, prior)
        self.assertEqual(first["duration_seconds"], 60)
        self.assertEqual(repeat["retained_from_job"], 101)
        self.assertIsNone(repeat["duration_seconds"])
        with self.assertRaises(ValueError):
            t.job_record(job, 1, 2, SHA, prior)

    def test_missing_retry_and_duplicate_pages(self):
        latest = dict(id=1, head_sha=SHA, status="completed", conclusion="success", path="ci.yml",
                      run_attempt=2, created_at=START, updated_at=END, event="push",
                      repository={"full_name": t.REPO})
        with patch.object(t, "api", return_value=latest), self.assertRaisesRegex(ValueError, "attempt"):
            t.collect_run(SHA, 1)
        with patch.object(t, "api", return_value={"total_count": 2, "jobs": [{"id": 1}]}):
            with self.assertRaisesRegex(ValueError, "duplicate"):
                t.pages("test", "jobs")

    def test_copied_cancellation_needs_matching_original(self):
        job = dict(id=1, head_sha=SHA, name="macOS", run_id=1, run_attempt=1, created_at=START,
                   started_at=START, completed_at=END, conclusion="cancelled", labels=["macos"],
                   runner_name="", steps=[], status="completed")
        later = dict(job, id=2, run_attempt=2, created_at="2026-12-31T12:01:15Z",
                     started_at="2026-12-31T12:01:15Z")
        prior = {}
        with self.assertRaises(ValueError):
            t.job_record(later, 1, 2, SHA, prior)
        t.job_record(job, 1, 1, SHA, prior)
        copy = t.job_record(later, 1, 2, SHA, prior)
        self.assertEqual(copy["retained_from_job"], 1)
        self.assertTrue(copy["clock_skew"])
        self.assertIsNone(copy["duration_seconds"])

    def test_parallel_max_then_serial(self):
        graph = {"A": (30, []), "B": (50, []), "C": (20, ["B", "A"])}
        self.assertEqual(path.longest(graph)["C"], (70, ["B", "C"]))
        for bad in ((1, ["C"]), (1, ["missing"]), (float("nan"), []), (True, []), (-1, [])):
            with self.assertRaises(ValueError):
                path.longest({**graph, "A": bad})

    def test_external_markers_are_required_and_ordered(self):
        stamp = lambda n: f"2026-12-31T12:{n:02d}:00Z"
        roles = [("ci", "push", 0), ("codeql", "push", 0), ("release", "workflow_dispatch", 0),
                 ("release-plz", "workflow_dispatch", 2), ("release", "release", 3)]
        runs = [dict(path=f".github/workflows/{name}.yml", event=event, head_sha=SHA,
                     conclusion="success", created_at=stamp(n), updated_at=stamp(n+1))
                for name, event, n in roles]
        docs = dict(head_sha="b"*40, completed_at=stamp(6), conclusion="success")
        observed = dict(sha=SHA, pages=docs, runs=runs, last=stamp(6))
        events = dict(merged=stamp(0), approved=stamp(2), registry=stamp(3), signatures=stamp(4),
                      clean_install=stamp(5), smoke=stamp(6), public_guide=stamp(7),
                      quality_data=stamp(8), fallback=stamp(7))
        markers = dict(schema=1, sha=SHA, docs_sha=docs["head_sha"], install_method="archive", events=events)
        result = t.observed_cycle(observed, markers)
        self.assertEqual(result["full_cycle_seconds"], 480)
        self.assertEqual(result["dispatch_to_end_seconds"], 360)
        for change in (dict(docs_sha="d"*40), dict(events=dict(events, public_guide=stamp(2))),
                       dict(events={k:v for k,v in events.items() if k != "smoke"})):
            with self.assertRaises(ValueError):
                t.observed_cycle(observed, {**markers, **change})

    def test_both_campaigns_and_publication(self):
        costs = dict.fromkeys([*path.TARGETS, "server_pair", "ci", "security", "packages", "docs_preview",
                               "reconcile", "q12_setup", "q12_local", "q12_native", "approval",
                               "publish", "sign_verify", "registry_readback", "install", "docs_public"], 0)
        costs.update(q12_local=150, q12_native=150, ci=240)
        self.assertEqual(path.estimate(costs)["over_budget_seconds"], 0)
        costs.update(publish=20, registry_readback=10, sign_verify=9)
        self.assertEqual(path.estimate(costs)["over_budget_seconds"], 30)
        del costs["install"]
        with self.assertRaises(ValueError):
            path.estimate(costs)

    def test_early_local_requires_both_inputs_and_keeps_sampling_serial(self):
        costs = dict.fromkeys([*path.TARGETS, "server_pair", "ci", "security", "packages", "docs_preview",
                               "reconcile", "q12_setup", "q12_local", "q12_native", "approval",
                               "publish", "sign_verify", "registry_readback", "install", "docs_public"], 0)
        costs.update(q12_local=150, q12_native=150, server_pair=60, q12_setup=5)
        arm = "aarch64-apple-darwin"
        costs[arm] = 220
        with self.assertRaises(ValueError):
            path.estimate(costs, early_local=True)
        costs.update(local_cli=100, native_setup=10)
        with self.assertRaises(ValueError):
            path.estimate(costs)
        result = path.estimate(costs, early_local=True)
        self.assertEqual(result["finish"]["q12_local"], 255)
        self.assertEqual(result["seconds"], 415)
        costs[arm] = 300
        self.assertEqual(path.estimate(costs, early_local=True)["seconds"], 460)
        costs["security"] = 600
        self.assertEqual(path.estimate(costs, early_local=True)["seconds"], 600)
