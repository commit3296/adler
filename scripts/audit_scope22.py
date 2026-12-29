"""Stage 07 aggregate coverage and private execution parity. Loopback and synthetic files only."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from audit_parity import redaction, require, session, tool
from audit_saved_reports import record, resource, write

FIELDS = set("schema_version catalog lineage listed plaintext_blocked unsupported_constraints overlap "
             "policy_blocked eligible_ceiling unknown_upstream without_non_source_tag unknown_validation".split())


def coverage(binary, root, history, env, run, custom):
    cases = 0
    for source, flags, path in [("combined", [], None), ("base", ["--no-wmn"], None),
                                ("custom", [], custom)]:
        with session(binary, root, history, path, env, flags=flags) as request:
            for cli, filters in [([], {}), (["--tag", "dev"], {"tag": ["dev"]}),
                                 (["--only", "missingMarker07"], {"only": ["missingMarker07"]}),
                                 (["--top", "5"], {"top": 5})]:
                args = ["--sites", path] if path else flags
                output = json.loads(run("--coverage", "--format", "json", *args, *cli).stdout)
                require(set(output) == FIELDS and output["schema_version"] == 1, "coverage shape")
                require(output["catalog"] == source and output["lineage"] ==
                        ("unknown" if path else "bundled"), "coverage origin")
                require(all(type(output[k]) is int and 0 <= output[k] <= output["listed"]
                            for k in FIELDS - {"schema_version", "catalog", "lineage"}), "aggregate types")
                require(output["policy_blocked"] == output["plaintext_blocked"]
                        + output["unsupported_constraints"] - output["overlap"]
                        == output["listed"] - output["eligible_ceiling"], "distinct blocks")
                require(output == request("coverage", filters), "web coverage")
                if source == "base":
                    require(output == json.loads(tool(run, "catalog_coverage", **filters)), "MCP coverage")
                cases += 1
    return cases


def reports(request, run, history, root, previous):
    cases = [
        ("complete", 1, 1, 0, 0, "finished"),
        ("partial", 100, 1, 0, 99, "incomplete"),
        ("under", 0, 1, 0, 0, "incomplete"),
        ("stopped", 5, 1, 4, 0, "interrupted"),
        ("duplicate", 2, 1, 0, 1, "incomplete"),
        ("conflict", 1, 0, 0, 0, "finished"),
    ]
    for name, selected, completed, cancelled, unreturned, status in cases:
        data = dict(record(name, 2000), site_count=selected, username=name + "Marker07")
        if name == "stopped":
            data.update(interrupted=True)
        if name in ("duplicate", "conflict"):
            extra = "found" if name == "duplicate" else "not_found"
            data["outcomes"].append(dict(data["outcomes"][0], kind=extra))
            data["summary"][extra] += 1
        if name == "partial":
            data["request_context"] = dict(username=data["username"], nsfw=False, catalog_size=103)
        source = write(history, name, data)
        before = source.read_bytes()
        route = "scan/" + name + "/report?format=json"
        args = ["--report-scan", name, "--report-format", "json"]
        report = json.loads(run(*args).stdout)
        require(report == request(route) == resource(run, "reports/" + name)
                == json.loads(tool(run, "get_investigation_report", scan_id=name)), "private report")
        scope = dict(selected=max(1, selected), completed=completed, unresolved=1 - completed,
                     cancelled=cancelled, unreturned=unreturned, status=status,
                     excluded=3 if name == "partial" else None)
        require(report["schema_version"] == 6 and report["execution"] == scope, "execution counts")
        require(request("scan/" + name)["execution"] == scope, "snapshot counts")
        rows = len(data["outcomes"])
        require(report["summary"]["total"] == rows, "outcome rows")
        summary = dict(found=0 if name == "conflict" else rows, not_found=0,
                       uncertain=rows if name == "conflict" else 0)
        for public in [run(*args, "--redacted").stdout, request(route + "&redacted=true", raw=True)]:
            redaction(public, "json", summary)
        if name == "partial":
            for lang, warning in [("en", "Incomplete scope"), ("ru", "Неполные данные")]:
                overview = run("--report-scan", name, "--report-overview", lang).stdout
                require(warning in overview and "99" in overview and "100" in overview, "overview")
            manifest = root / "new.json"
            original = run(*args, "--report-manifest", manifest).stdout
            replay = ["--replay-manifest", manifest, "--report-format", "json"]
            require(run(*replay).stdout == original, "exact replay")
            old = root / "old.json"
            if previous:
                prior = run(*args, "--report-manifest", old, executable=previous).stdout
                require(json.loads(prior)["schema_version"] == 5 and
                        json.loads(old.read_bytes())["interpretation"] == "saved_report_v5_points_v3_timeline_v2",
                        "previous report interpretation")
                require(run("--replay-manifest", old, "--report-format", "json",
                            executable=previous).stdout == prior, "old exact replay")
                rejected = run(*replay, executable=previous, check=False)
                require(rejected.returncode > 0 and not rejected.stdout and
                        "unsupported manifest or interpretation" in rejected.stderr, "rollback rejection")
            else:
                payload = json.loads(manifest.read_bytes())
                payload["interpretation"] = "saved_report_v5_points_v3_timeline_v2"
                old.write_text(json.dumps(payload))
            rejected = run("--replay-manifest", old, check=False)
            require(rejected.returncode > 0 and not rejected.stdout and
                    "unsupported manifest or interpretation" in rejected.stderr, "old interpretation")
        require(source.read_bytes() == before, "history unchanged")
    return len(cases)


def audit(binary, previous):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        history = root / "history"
        history.mkdir()
        env = dict(HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp, PATH=os.defpath,
                   USERPROFILE=tmp, NO_PROXY="127.0.0.1")

        def run(*args, executable=binary, check=True, **options):
            return subprocess.run([executable, "--scans-dir", history, *args], env=env, cwd=root,
                                  check=check, text=True, capture_output=True, timeout=30, **options)

        site = dict(name="PrivateMarker07", tags=["dev"], url="http://example.invalid/{username}",
                    regex_check="[", signals=[dict(kind="status_found", codes=[200])])
        custom = write(root, "sites", {"sites": [site]})
        listings = coverage(binary, root, history, env, run, custom)
        require(not list(history.iterdir()), "coverage created history")
        with session(binary, root, history, custom, env) as request:
            checked = reports(request, run, history, root, previous)
        return dict(coverage_cases=listings, private_cases=checked, report_schema=6,
                    public_fields=6, replay_exact=True, old_interpretation_rejected=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--previous", type=Path, help="also test a real v0.21.0 manifest and rollback")
    args = parser.parse_args()
    print(json.dumps(audit(args.binary.resolve(), args.previous and args.previous.resolve()), sort_keys=True))
