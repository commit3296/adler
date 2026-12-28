"""Characterize saved history using isolated, artificial records only.

This prints observations, including discrepancies. It does not treat the
observed behavior as the desired contract for a future release.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from audit_saved_reports import record, resource, web_results, write


def observe(binary, root):
    directory = root / "history"
    directory.mkdir()
    env = {"HOME": str(root), "XDG_CACHE_HOME": str(root),
           "XDG_CONFIG_HOME": str(root), "PATH": os.defpath}
    if "SystemRoot" in os.environ:
        env["SystemRoot"] = os.environ["SystemRoot"]

    def run(*args, **options):
        return subprocess.run(
            [binary, *args, "--scans-dir", directory], cwd=root, env=env,
            capture_output=True, text=True, timeout=15, check=True, **options,
        )

    def report(key):
        return json.loads(run("--report-scan", key, "--report-format", "json").stdout)

    def snapshot():
        return {p.name: p.read_bytes() for p in directory.iterdir()}

    old = record("old", 1700000000000)
    old["summary"]["found"] = 9
    write(directory, "old", old)
    write(directory, "latest", record("latest", 1700000001000))
    legacy = record("legacy", 0, site="Legacy")
    del legacy["created_at_ms"], legacy["schema_version"]
    write(directory, "legacy", legacy)
    before = snapshot()
    recent = resource(run, "scans/recent")["scans"]
    rows = {row["id"]: row for row in recent}
    raw = resource(run, "scans/old")
    cli = report("old")
    web = web_results(binary, directory)[1]
    legacy_report = report("legacy")
    cache = root / "cache.json"
    cache.write_text("{}", encoding="utf-8")
    watch = root / "watch"
    watch.mkdir()
    baseline = write(watch, "fixture", {})
    run("--cache-clear", "--cache-path", cache)
    if before != snapshot():
        raise RuntimeError("history changed during probe")
    return {
        "version": run("--version").stdout.splitlines()[0],
        "found_with_stale_summary": {
            "input_count": len(old["outcomes"]),
            "stored_summary": old["summary"]["found"],
            "cli_report": cli["summary"]["found"],
            "web_report": web["summary"]["found"],
            "mcp_recent": rows["old"]["found"],
            "mcp_document": raw["summary"]["found"],
        },
        "undated_record": {
            "mcp_started_at": rows["legacy"]["started_at"],
            "own_event_ms": [e.get("observed_at_ms") for e in legacy_report["timeline"]],
            "included_in_dated_report": any(e.get("scan_id") == "legacy"
                                            for e in cli["timeline"]),
        },
        "cache_clear": {
            "cache_removed": not cache.exists(),
            "watch_marker_preserved": baseline.read_bytes() == b"{}",
            "history_unchanged": True,
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        print(json.dumps(observe(args.binary.resolve(), Path(temp)), indent=2))
