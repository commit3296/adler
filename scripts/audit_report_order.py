"""Characterize duplicate labels in synthetic v0.20.0 history, without scans."""
import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import subprocess
import tempfile

from audit_saved_reports import record, resource, web_results, write

KINDS = ("found", "not_found", "uncertain")


def observe(binary, root, prior, kinds, distinct=False, check=False):
    directory = root / "history"
    directory.mkdir()
    if prior:
        write(directory, "old", record("old", 1000))
    latest = record("latest", 2000)
    latest["site_count"] = len(kinds)
    latest["summary"] = {k: kinds.count(k) for k in KINDS}
    latest["outcomes"] = [record("latest", 2000, site="Example" if not distinct else k,
                                 kind=k)["outcomes"][0] for k in kinds]
    write(directory, "latest", latest)

    def digest():
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(directory.iterdir())}

    def run(*args, **opts):
        return subprocess.run([binary, *args, "--scans-dir", directory],
                              cwd=root, env=dict(os.environ, HOME=str(root),
                                                  XDG_CONFIG_HOME=str(root), XDG_CACHE_HOME=str(root)),
                              capture_output=True, check=True, text=True, timeout=20, **opts)

    before = digest()
    report = json.loads(run("--report-scan", "latest", "--report-format", "json").stdout)
    mixed = not distinct and len(set(kinds)) > 1
    if check:
        expected = [0, 0, 2] if mixed else [kinds.count(k) for k in KINDS]
        if [report["summary"][k] for k in KINDS] != expected:
            raise RuntimeError(f"unexpected row counts {kinds}")
        if not distinct:
            diagnostic = report["integrity"]
            issue = "conflict" if mixed else "duplicate"
            if (diagnostic["issues"] != [{"kind": issue, "offsets": [0, 1]}]
                    or diagnostic["source_rows"] != 2
                    or diagnostic["definite_sites"] != int(not mixed and kinds[0] != "uncertain")):
                raise RuntimeError(f"invalid diagnostic {kinds}")
        if mixed:
            redacted = json.loads(run("--report-scan", "latest", "--report-format", "json", "--redacted").stdout)
            if redacted != dict(redacted=True, replayable=False, total=2, found=0, not_found=0, uncertain=2):
                raise RuntimeError("unexpected redacted fields or counts")
            for fmt in ("markdown", "html"):
                export = run("--report-scan", "latest", "--report-format", fmt).stdout
                if "Review saved outcomes" not in export:
                    raise RuntimeError(f"missing {fmt} diagnostic")
    if prior and mixed:
        _, _, web, web_events, removed = web_results(binary, directory)
        if check:
            raw = resource(run, "scans/latest")
            diff = resource(run, "scans/old/diff/latest")
            if (removed or diff["removed_found"] or raw["integrity"] != report["integrity"]
                    or any(r["kind"] != "uncertain" for r in raw["outcomes"])
                    or any(e["scan_id"] == "latest" for e in web_events)):
                raise RuntimeError("client decisions differ")
        if report != web or report != resource(run, "reports/latest"):
            raise RuntimeError("client projection mismatch")
    if digest() != before:
        raise RuntimeError("read modified synthetic history")
    return dict(prior_found=prior, distinct_labels=distinct, kinds=kinds,
                counts=[report["summary"][k] for k in KINDS],
                mismatch=report.get("summary_mismatch", False),
                events=sorted((e["site"], e["kind"]) for e in report.get("timeline", [])
                              if e["scan_id"] == "latest"))


def audit(binary, check=False):
    cases = []
    for prior in [False, True]:
        for pair in itertools.product(KINDS, repeat=2):
            with tempfile.TemporaryDirectory() as tmp:
                cases.append(observe(binary, Path(tmp), prior, pair, check=check))
    for order in [("found", "not_found"), ("not_found", "found")]:
        with tempfile.TemporaryDirectory() as tmp:
            cases.append(observe(binary, Path(tmp), False, order, distinct=True, check=check))
    if check:
        if len(cases) != 20:
            raise RuntimeError("unexpected denominator")
        for row in cases:
            if not row["distinct_labels"] and len(set(row["kinds"])) > 1 and row["events"]:
                raise RuntimeError(f"conflict changed timeline {row}")
    return {"suite": "saved-order-v1", "version": subprocess.check_output(
        [binary, "--version"], text=True).splitlines()[0], "cases": cases}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    print(json.dumps(audit(args.binary.resolve(), args.check), indent=2))
