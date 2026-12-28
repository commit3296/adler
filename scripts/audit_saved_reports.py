"""Exercise saved-report semantics using synthetic files and an isolated cache.

No live scans or reads from an existing scan directory. With --check, also
compare a loopback Web server and MCP against the CLI and fail on regressions.
"""

import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import time
import urllib.request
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


def web_results(binary, directory):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        addr = f"127.0.0.1:{sock.getsockname()[1]}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(path):
        with opener.open(f"http://{addr}/api/{path}", timeout=5) as response:
            return json.load(response)

    with subprocess.Popen(
        [binary, "--web", "--web-bind", addr, "--scans-dir", directory],
        env=dict(os.environ, XDG_CACHE_HOME=str(directory.parent)),
        stdout=subprocess.DEVNULL,
    ) as server:
        try:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("Web server exited during startup")
                try:
                    get("health")
                    break
                except OSError:
                    time.sleep(0.05)
            else:
                raise TimeoutError("Web server startup")
            return ([r["scan_id"] for r in get("scans")],
                    get("scan/old/report"), get("scan/latest/report"),
                    get("scans/timeline/fixture")["events"],
                    get("scans/old/diff/latest").get("removed_found", []))
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()


def resource(run, uri):
    reply = mcp(run, "resources/read", {"uri": "adler://" + uri})
    if "error" in reply:
        return {"error": reply["error"]["message"]}
    return json.loads(reply["result"]["contents"][0]["text"])


def audit(binary, root, check=False):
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
    original = report("old")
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
    if check:
        broken.write_text("{", encoding="utf-8")
        write(directory, "copy", old)
        write(directory, "latest", record("latest", 1700000001000, kind="uncertain"))
        write(directory, "back", record("back", 1700000002000))
        before = {f.name: f.read_bytes() for f in directory.iterdir()}
        def unchanged():
            return before == {f.name: f.read_bytes() for f in directory.iterdir()}

        cli_old, cli_latest, cli_events = report("old"), report("latest"), events("back")
        cli_clean = unchanged()
        ids, web_old, web_latest, web_events, web_removed = web_results(binary, directory)
        web_clean = unchanged()
        mcp_old, mcp_latest = resource(run, "reports/old"), resource(run, "reports/latest")
        mcp_events = resource(run, "timelines/fixture").get("events", [])
        mcp_diff = resource(run, "scans/old/diff/latest")
        expected = [["latest", "2023-11-14T22:13:21Z"], ["old", "2023-11-14T22:13:20Z"]]
        first_event = [["Example", "added_found", "old", "new found"]]
        def resumed(rows):
            return [e["kind"] for e in rows] == ["first_seen"]

        observations = {
            "old_report": {"cli": original == cli_old, "web": original == web_old,
                           "mcp": original == mcp_old},
            "latest_report": {"cli": cli_latest["summary"]["uncertain"] == 1,
                              "web": cli_latest == web_latest, "mcp": cli_latest == mcp_latest},
            "scope": {"cli": [e for e in result["changed_scope"] if e[0] == "Example"] == first_event},
            "deadline": {"cli": result["uncertain"] == first_event},
            "negative": {"cli": result["not_found"] == first_event + [
                ["Example", "removed_found", "latest", "found -> not_found"]]},
            "resumed": {"cli": cli_events == first_event, "web": resumed(web_events),
                        "mcp": resumed(mcp_events)},
            "diff": {"web": not web_removed, "mcp": "error" not in mcp_diff and mcp_diff.get("removed_found") == []},
            "order": {"mcp": result["mcp_newest_first"] == result["mcp_with_unrelated_json"] == expected},
            "web_history": {"web": ids == ["back", "latest", "old"]},
            "copy": {"cli": result["one_prior"] == result["one_prior_plus_copy"]},
            "reject": {"cli": not result["mismatched_id_accepted"] and not result["unknown_schema_accepted"]},
            "neighbors": {"mcp": result["timeline_clean"] == result["timeline_with_truncated_file"] == 2,
                          "cli": result["cli_still_reads_valid_report"]},
            "read_only": {"cli": cli_clean, "web": web_clean, "mcp": unchanged()},
        }
        result["consumer_checks"] = observations
        result["checks"] = {key: all(row.values()) for key, row in observations.items()}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--check", action="store_true", help="enforce the v0.19 history contract")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        result = audit(args.binary.resolve(), Path(temp), args.check)
        print(json.dumps(result, indent=2))
        if args.check and not all(result["checks"].values()):
            raise SystemExit("Saved report contract failed")
