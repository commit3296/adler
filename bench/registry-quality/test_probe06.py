"""Test the saved projection observer without using a live site or reference labels."""

import hashlib
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from probe06 import observe

BINARY = Path("dummy")
ACCOUNT = {"site": "Example", "url": "https://example.invalid/fixture"}


def case(*kinds, key="sample", scan_id="case"):
    fixture = dict(scan_id=scan_id, username="fixture",
                   outcomes=[dict(ACCOUNT, kind=k) for k in kinds])
    payload = json.dumps(fixture, sort_keys=True, separators=(",", ":")).encode()
    return dict(id=key, fixture=fixture, fixture_sha256=hashlib.sha256(payload).hexdigest())


def report(*kinds):
    summary = dict(total=len(kinds), found=kinds.count("found"), not_found=kinds.count("not_found"),
                   uncertain=kinds.count("uncertain"))
    return dict(summary=summary, username="fixture", schema_version=5,
                found_accounts=[ACCOUNT] * summary["found"],
                uncertain_accounts=[ACCOUNT] * summary["uncertain"])


def reply(data, code=0):
    return subprocess.CompletedProcess([], code, stdout=data if isinstance(data, bytes)
                                       else json.dumps(data).encode())


@patch("probe06.subprocess.run")
class ProbeTests(unittest.TestCase):
    def test_frozen_bindings_before_execution(self, run):
        first = case("found")
        altered = case("found", key="altered")
        altered["fixture"]["outcomes"].clear()
        for other in [first, altered, case("found", key="second", scan_id="../other")]:
            with self.assertRaises(ValueError):
                observe(BINARY, [first, other])
        run.assert_not_called()

    def test_exclusions_isolation_and_mixed_rows(self, run):
        roots = []

        def fake(args, cwd, env, **kwargs):
            roots.append(cwd)
            self.assertEqual(Path(env["HOME"]), cwd)
            self.assertEqual(args[1:], ["--scans-dir", cwd / "history", "--report-scan", "case",
                                        "--report-format", "json"])
            scan = json.loads((cwd / "history" / "case.json").read_bytes())
            return reply(report(*(row["kind"] for row in scan["outcomes"])))

        run.side_effect = fake
        cases = [case("found", "not_found"), case("not_found", "found", key="reverse"),
                 case("found", "found", key="copy"), case("not_found", key="negative"),
                 dict(id="excluded", exclusion="out of scope")]
        result = observe(BINARY, cases)
        self.assertEqual([(r["outcome"], r["reason"]) for r in result],
                         [("uncertain", "mixed_rows")] * 2 + [("found", None), ("not_found", None)])
        self.assertEqual(result[0]["mixed_counts"], dict(found=1, not_found=1, uncertain=0))
        self.assertEqual(result[0]["mixed_counts"], result[1]["mixed_counts"])
        self.assertNotIn("mixed_counts", result[2])
        self.assertEqual(len(set(roots)), 4)
        self.assertFalse(any(root.exists() for root in roots))

    def test_reason_tags_only(self, run):
        for reason, expected in [(None, "missing_reason"), ("deadline", "deadline"),
                                 ({"network": "private"}, "network")]:
            data = report("uncertain")
            data["uncertain_accounts"] = [dict(ACCOUNT, reason=reason)]
            run.return_value = reply(data)
            row, = observe(BINARY, [case("found")])
            self.assertEqual(row["outcome"], "uncertain")
            self.assertEqual(row["reason"], expected)
            self.assertNotIn("private", json.dumps(row))

    def test_nonresponses_and_errors_are_not_abstentions(self, run):
        run.side_effect = [reply(b" "), reply(report("found"), code=1),
                           subprocess.TimeoutExpired("cmd", 1), FileNotFoundError(),
                           reply(b'{"summary":'), reply(b'{"x":1,"x":2}'), reply(report("not_found"))]
        rows = observe(BINARY, [case("found", key=str(i)) for i in range(7)])
        self.assertEqual([r["outcome"] for r in rows], ["missing"] + ["failed"] * 5 + ["not_found"])
        self.assertEqual([r["stage"] for r in rows], ["execution"] * 4 + ["decode"] * 2 + [None])

    def test_damaged_reports(self, run):
        data = report("found")
        mutations = [dict(data, summary=dict(data["summary"], found=x)) for x in (True, -1, 2)]
        mutations.extend([{}, dict(data, found_accounts=[]), dict(data, username="unrelated"),
                          dict(data, found_accounts=[dict(ACCOUNT, site="Other")]), report()])
        for mutation in mutations:
            run.return_value = reply(mutation)
            row, = observe(BINARY, [case("found")])
            self.assertEqual((row["outcome"], row["stage"]), ("failed", "projection"))

    def test_changed_input_is_a_failed_probe(self, run):
        def mutate(*args, cwd, **kwargs):
            (cwd / "history" / "case.json").write_text("{}")
            return reply(report("found"))

        run.side_effect = mutate
        row, = observe(BINARY, [case("found")])
        self.assertEqual((row["outcome"], row["stage"]), ("failed", "source"))
