"""Characterize saved history using isolated, artificial records only.

Use --baseline to check the v0.19.0 characterization or --check to enforce
the current projection contract. Use --previous for the v0.20.0 model. Without either flag, print observations.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from audit_saved_reports import record, resource, web_results, write


def observe(binary, root, *, model=3):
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
    old["outcomes"][0].update(extension="kept", confidence={"score": 99, "label": "verified"})
    old["outcomes"][0]["evidence"] = ["status", "status"]
    write(directory, "old", old)
    write(directory, "latest", record("latest", 1700000001000))
    legacy = record("legacy", 0, site="Legacy")
    del legacy["created_at_ms"], legacy["schema_version"]
    write(directory, "legacy", legacy)
    for version in range(1, 5):
        key = f"schema{version}"
        data = record(key, 0, site=key)
        data["schema_version"] = version
        write(directory, key, data)
    before = snapshot()
    corpus = json.dumps({k: json.loads(v) for k, v in before.items()},
                        sort_keys=True, separators=(",", ":")).encode()
    recent = resource(run, "scans/recent")["scans"]
    rows = {row["id"]: row for row in recent}
    raw = resource(run, "scans/old")
    cli = report("old")
    mcp_report = resource(run, "reports/old")
    web_ids, web, _, events, _ = web_results(binary, directory)
    mcp_events = resource(run, "timelines/fixture")["events"]
    views = (cli, web, rows["old"], raw)
    revisions = {view.get("revision") for view in views}
    score = raw["outcomes"][0]["confidence"]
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
        "fixture_sha256": hashlib.sha256(corpus).hexdigest(),
        "version": run("--version").stdout.splitlines()[0],
        **({"model": score.get("model_version")} if score.get("model_version") in (2, 3) else {}),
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
            "own_event_ms": [e.get("observed_at_ms") for e in legacy_report.get("timeline", [])],
            "included_in_dated_report": any(e.get("scan_id") == "legacy"
                                            for e in cli["timeline"]),
        },
        "contract": {
            "report_parity": cli == web == mcp_report,
            "revision_parity": len(revisions) == 1 and bool(cli.get("revision")),
            "diagnostics": all(view.get("summary_mismatch") for view in views),
            "legacy_flag": legacy_report.get("undated") is True,
            "order": web_ids == list(rows) == ["latest", "old", "schema1", "schema2",
                                                "schema3", "schema4", "legacy"],
            "epoch_retained": all(rows[f"schema{n}"]["started_at"] == "1970-01-01T00:00:00Z"
                                  for n in range(1, 5)),
            "timeline": all({e["scan_id"] for e in timeline} ==
                            {"schema1", "schema2", "schema3", "schema4", "old"}
                            for timeline in (events, mcp_events, cli["timeline"])),
            "extension": raw["outcomes"][0].get("extension") == "kept",
            "interpretation": score.get("legacy_score") == 99 and score["score"] == 70
                              and score.get("verification") == "unknown"
                              and score["label"] == "medium" and score.get("model_version") == model
                              and all(view["found_accounts"][0]["confidence"] == score
                                      for view in (cli, web)),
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
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--baseline", action="store_true")
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--previous", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        observation = observe(args.binary.resolve(), Path(temp), model=2 if args.previous else 3)
    print(json.dumps(observation, indent=2))
    if args.check or args.baseline or args.previous:
        fixture = Path(__file__).with_name("fixtures") / "history-v0.19.0.json"
        baseline = json.loads(fixture.read_text(encoding="utf-8"))
        if observation["fixture_sha256"] != baseline["fixture_sha256"]:
            raise SystemExit("history fixture changed, review the baseline")
        if args.baseline and observation != baseline:
            raise SystemExit("v0.19.0 characterization mismatch")
    if args.check or args.previous:
        counts = observation["found_with_stale_summary"]
        undated = observation["undated_record"]
        if not (counts["cli_report"] == counts["web_report"] == counts["mcp_recent"]
                == counts["mcp_document"] == 1
                and undated["mcp_started_at"] is None
                and undated["own_event_ms"] == []
                and not undated["included_in_dated_report"]
                and all(observation["cache_clear"].values())
                and all(observation["contract"].values())):
            raise SystemExit("history projection contract mismatch")
