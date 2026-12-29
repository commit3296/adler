"""Exercise v0.23 saved-history integrity through CLI, Web and MCP on local fixtures."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from audit_ephemeral import isolated_env
from audit_parity import counts, redaction, require, session, tool
from audit_rollback import inventory, check_rejection
from audit_saved_reports import record, resource, write

OLD = "saved_report_v6_points_v3_timeline_v2"
NEW = "saved_report_v6_points_v3_timeline_v3"


def fixtures(history):
    def add(key, user, at, rows, **extra):
        scan = record(key, at)
        results = []
        for site, kind, revision in rows:
            row = record(key, at, kind=kind)["outcomes"][0]
            row["provenance"] = dict(site_id=site, rule_revision=revision)
            results.append(row)
        scan.update(username=user, outcomes=results, site_count=len(rows), summary=counts(results))
        scan.update(extra)
        write(history, key, scan)

    first = ("id", "found", "A")
    last = ("id", "not_found", "A")
    add("partial", "partial", 1000, [first], status="incomplete")
    add("stop", "stop", 1000, [first], status="interrupted", site_count=3,
        request_context=dict(username="stop", nsfw=False, catalog_size=2))
    for key, middle, revision in (("rollback", "uncertain", "B"), ("negative", "not_found", "B"),
                                  ("continuous", "uncertain", "A")):
        add(key + "first", key, 1000, [first])
        add(key + "middle", key, 2000, [("id", middle, revision)])
        add(key, key, 3000, [last])
    padded = (" id ", "found", "A")
    add("padded", "padded", 1000, [padded, last])
    add("reversed", "reversed", 1000, [last, padded])


def replay(run, root, previous):
    args = ["--report-format", "json"]
    old, new = root / "old.json", root / "new.json"

    def capture(binary, path, interpretation):
        result = run(*args, "--report-scan", "rollback", "--report-manifest", path, binary=binary)
        require(json.loads(path.read_bytes())["interpretation"] == interpretation, "manifest version")
        exact = run(*args, "--replay-manifest", path, binary=binary)
        require(exact.stdout == result.stdout, "exact replay")
        return json.loads(result.stdout)

    def reject(binary, path):
        check_rejection(run(*args, "--replay-manifest", path, binary=binary, check=False),
                        "unsupported manifest or interpretation")

    current = capture(None, new, NEW)
    if previous:
        original = capture(previous, old, OLD)
        require(any(e["kind"] == "removed_found" for e in original.get("timeline", [])),
                "old rollback fixture must reproduce")
        require(not any(e["kind"] == "removed_found" for e in current.get("timeline", [])),
                "candidate rollback boundary")
        reject(previous, new)
        require(original == capture(previous, root / "rollback.json", OLD), "rollback changed previous view")
    else:
        payload = json.loads(new.read_bytes())
        payload["interpretation"] = OLD
        old.write_text(json.dumps(payload))
    reject(None, old)


def audit(candidate, previous, root):
    history = root / "history"
    history.mkdir()
    fixtures(history)
    env = isolated_env(root)

    def run(*args, binary=None, **options):
        return subprocess.run([binary or candidate, "--scans-dir", history, *args], cwd=root,
                              env=env, text=True, capture_output=True, timeout=30,
                              check=options.pop("check", True), **options)

    before = inventory(history)
    replay(run, root, previous)
    require(inventory(history) == before, "replay changed history")
    checked = 0
    with session(candidate, root, history, None, env) as request:
        for skipped in (0, 1, 2):
            if skipped:
                (history / f"broken{skipped}.json").write_text("broken")
            before = inventory(history)
            for key in ("partial", "stop", "rollback", "negative", "continuous", "padded", "reversed"):
                args = ["--report-scan", key, "--report-format", "json"]
                route = f"scan/{key}/report?format=json"
                report = json.loads(run(*args).stdout)
                require(report == request(route) == resource(run, "reports/" + key)
                        == json.loads(tool(run, "get_investigation_report", scan_id=key)),
                        "private report parity " + key)
                require(report.get("history_directory_skipped") == (skipped or None), "skipped files")
                scope = report["execution"]
                require(scope["selected"] == sum(scope[k] for k in
                        ("completed", "unresolved", "cancelled", "unreturned")), "partition")
                if key in ("partial", "stop"):
                    require(scope["status"] == "incomplete" and scope["excluded"] is None
                            and scope["cancelled"] == (2 if key == "stop" else 0)
                            and scope.get("source_interrupted", False) is (key == "stop"), "source phase")
                elif key in ("padded", "reversed"):
                    require(scope["completed"] == 0 and scope["unresolved"] == 1 and
                            any(i["kind"] == "invalid_identity" and i["offsets"] == [0, 1]
                                for i in report["integrity"]["issues"]), "ambiguous identity")
                else:
                    removed = any(e["kind"] == "removed_found" for e in report.get("timeline", []))
                    require(removed == (key == "continuous"), "revision boundary " + key)
                summary = {k: report["summary"][k] for k in ("found", "not_found", "uncertain")}
                redaction(run(*args, "--redacted").stdout, "json", summary)
                redaction(request(route + "&redacted=true", raw=True), "json", summary)
                checked += 1
            require(inventory(history) == before, "reader modified history")
    return dict(private_cases=checked, public_cases=checked * 2, interpretation=NEW,
                previous_binary_checked=bool(previous), unchanged=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(audit(args.candidate.resolve(), args.previous and args.previous.resolve(),
                               Path(tmp)), sort_keys=True))
