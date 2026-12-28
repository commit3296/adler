"""Exercise saved-report semantics using synthetic files and an isolated cache.

No network requests, live scans or reads from an existing scan directory.
Print observations instead of enshrining the current behavior in assertions.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile


def record(key, timestamp, site="Example", kind="found"):
    row = {
        "site": site,
        "url": "https://example.invalid/fixture",
        "kind": kind,
        "elapsed_ms": 1,
        "evidence": [],
    }
    if kind == "uncertain":
        row["reason"] = "deadline"
    return {
        "schema_version": 5,
        "scan_id": key,
        "username": "fixture",
        "created_at_ms": timestamp,
        "site_count": 1,
        "elapsed_ms": 1,
        "summary": {v: int(v == kind) for v in ("found", "not_found", "uncertain")},
        "outcomes": [row],
    }


def write(directory, key, data):
    path = directory / f"{key}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def mcp(run, method, params):
    messages = [
        {"method": "initialize", "id": 1, "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "offline-audit", "version": "1"}}},
        {"method": "notifications/initialized"},
        {"method": method, "id": 2, "params": params},
    ]
    lines = "".join(json.dumps(dict(msg, jsonrpc="2.0")) + "\n" for msg in messages)
    replies = run("--mcp", input=lines).stdout.splitlines()
    return next(row for row in map(json.loads, replies) if row.get("id") == 2)


def history(run):
    reply = mcp(run, "tools/call", {"name": "get_scan_history", "arguments": {"limit": 10}})
    rows = json.loads(reply["result"]["content"][0]["text"])["scans"]
    return [[row["id"], row.get("started_at")] for row in rows]


def timeline(run):
    reply = mcp(run, "resources/read", {"uri": "adler://timelines/fixture"})
    if "error" in reply:
        return {"error": reply["error"]["message"]}
    return json.loads(reply["result"]["contents"][0]["text"])["scan_count"]


def audit(binary, root):
    directory = root / "history"
    directory.mkdir()

    def run(*args, **options):
        return subprocess.run(
            [binary, *args, "--scans-dir", directory],
            env=dict(os.environ, XDG_CACHE_HOME=str(root)),
            capture_output=True, check=True, text=True, timeout=15, **options,
        )

    def report(key):
        return json.loads(run("--report-scan", key, "--report-format", "json").stdout)

    def accepted(key):
        try:
            report(key)
        except subprocess.CalledProcessError:
            return False
        return True

    def events(key):
        return [[e["site"], e["kind"], e["scan_id"], e.get("detail")]
                for e in report(key)["timeline"]]

    old = record("old", 1700000000000)
    latest = record("latest", 1700000001000)
    first = write(directory, "old", old)
    result = {"version": run("--version").stdout.splitlines()[0],
              "original_events": events("old")}
    write(directory, "latest", record("latest", 1700000001000, site="Other"))
    result["old_report_after_new_file"] = events("old")
    result["changed_scope"] = events("latest")
    for kind in ("uncertain", "not_found"):
        write(directory, "latest", record("latest", 1700000001000, kind=kind))
        result[kind] = events("latest")

    second = write(directory, "latest", latest)
    os.utime(first, (1700000002, 1700000002))
    os.utime(second, (1700000001, 1700000001))
    result["mcp_newest_first"] = history(run)
    result["one_prior"] = report("latest")["found_accounts"][0]["confidence"]
    copy = write(directory, "copy", old)
    result["mismatched_id_accepted"] = accepted("copy")
    result["one_prior_plus_copy"] = report("latest")["found_accounts"][0]["confidence"]
    copy.unlink()
    result["timeline_clean"] = timeline(run)
    broken = directory / "broken.json"
    broken.write_text("{", encoding="utf-8")
    result["timeline_with_truncated_file"] = timeline(run)
    result["cli_still_reads_valid_report"] = accepted("latest")
    broken.unlink()
    future = write(directory, "future", dict(old, scan_id="future", schema_version=99))
    os.utime(future, (1700000003, 1700000003))
    result["unknown_schema_accepted"] = accepted("future")
    note = write(directory, "unrelated", {"note": "not a scan"})
    os.utime(note, (1700000004, 1700000004))
    result["mcp_with_unrelated_json"] = history(run)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    with tempfile.TemporaryDirectory() as temp:
        print(json.dumps(audit(parser.parse_args().binary.resolve(), Path(temp)), indent=2))
