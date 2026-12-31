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
        self.assertNotIn("duration_seconds", repeat)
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

    def test_parallel_max_then_serial(self):
        graph = {"A": (30, []), "B": (50, []), "C": (20, ["B", "A"])}
        self.assertEqual(path.longest(graph)["C"], (70, ["B", "C"]))
        for bad in ((1, ["C"]), (1, ["missing"]), (float("nan"), []), (True, []), (-1, [])):
            with self.assertRaises(ValueError):
                path.longest({**graph, "A": bad})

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
