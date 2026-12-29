"""Reproduce v0.21.0 validator and saved-report controls from pinned sources."""
import argparse
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
COMMIT = "9c74fe829fe28e458b1ece1ad9bcd42f5d514952"
FILES = ("audit21_catalog.py", "cohort06.py", "cohort06.json", "compare.py",
         "lab06.py", "metrics06.py", "snapshot.py",
         "merge_audit.py", "metadata.py", "probe06.py", "provenance.py")


def load_sources(root):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, timeout=20)

    if git("rev-parse", "refs/tags/v0.21.0^{commit}").decode().strip() != COMMIT:
        raise ValueError("unexpected v0.21.0 tag")
    folder = root / "bench/registry-quality"
    folder.mkdir(parents=True)
    for name in FILES:
        (folder / name).write_bytes(git("show", f"{COMMIT}:bench/registry-quality/{name}"))
    sys.path.insert(0, str(folder))
    try:
        import lab06
        import probe06
        import provenance
        for name in FILES:
            if name.endswith(".py") and Path(sys.modules[name[:-3]].__file__) != folder / name:
                raise ValueError(f"unexpected module source for {name}")
        groups = lab06.datasets()
        return groups, lab06.parse_controls, probe06._decision, provenance.validate_claim
    finally:
        sys.path.pop(0)


def evidence(root, validate):
    results = {}
    for key, note in (("valid", b"Reviewed the local synthetic fixture."), ("blank", b" ")):
        reference = hashlib.sha256(note).hexdigest()
        (root / (reference + ".md")).write_bytes(note)
        claim = dict(date="2026-12-01", expires="2026-12-31", rule_revision="a" * 64,
                     evidence_sha256=reference)
        results[key] = validate(claim, "validation", claim["rule_revision"], date(2026, 12, 28), root)
    return results


def controls(cases, parse):
    archive = json.loads((ROOT / "docs/evidence/v0.21.0/stage06.json").read_bytes())
    expected = {row["id"]: dict(row["candidate"], id=row["id"], fixture_sha256=row["fixture_sha256"])
                for row in archive["response_controls"]["transitions"]}
    mock = "CONTROL_JSON=" + json.dumps(["found", "not_found", "uncertain"] * 10)
    observed = parse(mock, cases)
    if len(observed) != 30 or {row["id"]: row for row in observed} != expected:
        raise ValueError("input-blind baseline no longer reproduces the archived output")
    return dict(input_blind_matches=len(observed), archived=len(expected))


def projections(binary, cases, decision):
    def project(fixture):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "case.json").write_text(json.dumps(fixture), encoding="utf-8")
            env = dict(HOME=tmp, USERPROFILE=tmp, XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp,
                       APPDATA=tmp, LOCALAPPDATA=tmp, PATH=os.defpath)
            if "SystemRoot" in os.environ:
                env["SystemRoot"] = os.environ["SystemRoot"]
            return json.loads(subprocess.check_output(
                [binary, "--scans-dir", tmp, "--report-scan", "case", "--report-format", "json"],
                cwd=tmp, env=env, stdin=subprocess.DEVNULL, timeout=20))

    clean = {r["fixture"]["username"]: project(r["fixture"]) for r in cases
             if r["condition"] == "clean" and r["variant"] is None}
    counts = dict(real_accepted=0, stale_accepted=0, distinct_revisions=0, undated=0, schema=0)
    for row in cases:
        if row["condition"] != "undated" and row["variant"] != "schema":
            continue
        counts["undated" if row["condition"] == "undated" else "schema"] += 1
        fixture = row["fixture"]
        real, stale = project(fixture), clean[fixture["username"]]
        counts["distinct_revisions"] += real["revision"] != stale["revision"]
        expected = decision(real, fixture)
        counts["real_accepted"] += 1
        counts["stale_accepted"] += decision(stale, fixture) == expected
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    version = subprocess.check_output([binary, "--version"], text=True, timeout=10)
    if version.splitlines()[0] != "adler 0.21.0" or f"commit:   {COMMIT[:12]}" not in version:
        raise ValueError("expected Adler v0.21.0 from the pinned commit")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        groups, parse, decision, validate = load_sources(root)
        result = dict(evidence=evidence(root, validate), controls=controls(groups["response_controls"], parse),
                      projections=projections(binary, groups["saved_projections"], decision))
    print(json.dumps(result, sort_keys=True))
