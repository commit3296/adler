"""Check list, detail and report agreement for mixed local history. No scans."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import tempfile

from audit_parity import KINDS, require, session, tool
from audit_saved_reports import record, resource, write


def fixtures(directory):
    # Tie an explicitly dated epoch with an undated import whose ID sorts first.
    legacy = record("absent", 0)
    del legacy["created_at_ms"], legacy["schema_version"]
    write(directory, "absent", legacy)
    write(directory, "epoch", record("epoch", 0, kind="not_found"))
    for key in ("conflict", "duplicate"):
        scan = record(key, 12)
        scan["outcomes"].append(dict(scan["outcomes"][0]))
        if key == "conflict":
            scan["outcomes"][1]["kind"] = "not_found"
        write(directory, key, scan)
    future = record("opaque", 15, kind="not_found")
    future["outcomes"][0]["reason"] = {"future": 7}
    write(directory, "opaque", future)
    write(directory, "mismatch", record("wrong", 20))
    (directory / "broken.json").write_bytes(b"{")


def concurrent_reads(request, directory, original):
    # Exercise the multi-worker threshold with competing list and detail
    # requests. No assumptions about available processors or thread ordering.
    for n in range(64):
        key = f"other{n:02}"
        write(directory, key, dict(record(key, 100 + n), username="other"))
    expanded = request("scans")
    require(len(expanded) == len(original) + 64 and expanded[-len(original):] == original,
            "history expansion")
    routes = ("scans", "scan/duplicate", "scan/conflict/report")
    expected = {route: request(route) for route in routes}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for route, response in zip(routes * 4, pool.map(request, routes * 4), strict=True):
            require(response == expected[route], "concurrent " + route)
    # Editing a file without changing its identity must invalidate the
    # interpreted revision on the next read, including under repeated use.
    updated = record("other63", 163, kind="not_found")
    write(directory, "other63", dict(updated, username="other"))
    newest = request("scans")[0]
    require(newest["revision"] != expanded[0]["revision"]
            and newest["revision"] == request("scan/other63")["revision"]
            and newest["summary"] == updated["summary"], "stale revision")


def check(binary, root):
    directory = root / "history"
    directory.mkdir()
    fixtures(directory)
    sites = write(root, "sites", {"sites": [{
        "name": "Unused", "url": "https://unused.invalid/{username}",
        "signals": [{"kind": "status_found", "codes": [200]}],
    }]})
    env = dict(HOME=str(root), XDG_CACHE_HOME=str(root), XDG_CONFIG_HOME=str(root), PATH=os.defpath)

    def run(*args, **options):
        return subprocess.run([binary, *args, "--scans-dir", directory], check=True, env=env,
                              cwd=root, capture_output=True, text=True, timeout=20, **options)

    def snapshot():
        return {p.name: p.read_bytes() for p in directory.iterdir()}

    original = snapshot()
    expected = {"opaque": (0, 0, 1), "conflict": (0, 0, 2), "duplicate": (2, 0, 0),
                "epoch": (0, 1, 0), "absent": (1, 0, 0)}
    index = json.loads(tool(run, "get_scan_history", limit=10))
    require(index["skipped"] == 2, "invalid files")
    require([r["id"] for r in index["scans"]] == list(expected), "MCP ordering")
    with session(binary, root, directory, sites, env) as request:
        rows = request("scans")
        require([r["scan_id"] for r in rows] == list(expected), "Web ordering")
        for row, entry in zip(rows, index["scans"], strict=True):
            key = entry["id"]
            detail = request("scan/" + key)
            raw = resource(run, "scans/" + key)
            report = request("scan/" + key + "/report")
            cli = json.loads(run("--report-scan", key, "--report-format", "json").stdout)
            require(cli == report == resource(run, "reports/" + key), "reports " + key)
            require(row["undated"] == (entry["started_at"] is None) == (key == "absent"),
                    "legacy timestamp " + key)
            views = (row, detail, raw, report)
            for view in (*views, entry):
                require(view["revision"] == entry["revision"] and bool(entry["revision"]), "revision " + key)
                require(view.get("summary_mismatch", False) == (key in ("opaque", "conflict", "duplicate")),
                        "summary mismatch flag " + key)
                counts = entry if view is entry else view["summary"]
                require(tuple(counts[k] for k in KINDS) == expected[key], "summary " + key)
            require(row["execution"] == detail["execution"] == entry["execution"] == raw["execution"],
                    "execution " + key)
            require(row["execution"]["completed"] == int(key not in ("conflict", "opaque")),
                    "distinct decisions " + key)
        require(snapshot() == original, "source changed")
        concurrent_reads(request, directory, rows)
    require(all((directory / k).read_bytes() == v for k, v in original.items()), "source changed")
    return dict(accepted=len(expected), rejected=index["skipped"], unchanged=True,
                concurrent_requests=12, revision_refreshed=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        print(json.dumps(check(args.binary.resolve(), Path(temp)), indent=2))
