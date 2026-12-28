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


def observe(binary, root, prior, kinds, distinct=False):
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
    if prior and not distinct and set(kinds) == {"found", "not_found"}:
        _, _, web, _, _ = web_results(binary, directory)
        if report != web or report != resource(run, "reports/latest"):
            raise RuntimeError("client projection mismatch")
    if digest() != before:
        raise RuntimeError("read modified synthetic history")
    return dict(prior_found=prior, distinct_labels=distinct, kinds=kinds,
                counts=[report["summary"][k] for k in KINDS],
                mismatch=report.get("summary_mismatch", False),
                events=sorted((e["site"], e["kind"]) for e in report.get("timeline", [])
                              if e["scan_id"] == "latest"))


def audit(binary):
    cases = []
    for prior in [False, True]:
        for pair in itertools.product(KINDS, repeat=2):
            with tempfile.TemporaryDirectory() as tmp:
                cases.append(observe(binary, Path(tmp), prior, pair))
    for order in [("found", "not_found"), ("not_found", "found")]:
        with tempfile.TemporaryDirectory() as tmp:
            cases.append(observe(binary, Path(tmp), False, order, distinct=True))
    return {"suite": "saved-order-v1", "version": subprocess.check_output(
        [binary, "--version"], text=True).splitlines()[0], "cases": cases}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.binary.resolve()), indent=2))
