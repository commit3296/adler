"""Check v0.23 reports while keeping the byte-pinned v0.21/v0.22 probe intact."""
import json
import os
from pathlib import Path
import subprocess

from audit_saved_reports import history, record, resource, timeline, web_results, write


def preserved(original, observed):
    # Broken JSON, mismatched ID, future schema and unrelated JSON.
    key = "history_directory_skipped"
    return key not in original and observed == {**original, key: 4}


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
        "old_report": {"cli": preserved(original, cli_old), "web": preserved(original, web_old),
                       "mcp": preserved(original, mcp_old)},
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
