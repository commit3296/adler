"""Run the versioned offline invariant suite, separate from vote labels."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from compare import ROOT, unique_keys
from metadata import summarize
from snapshot import digest

LEGACY = Path(__file__).with_name("invariants-v1.json")
MANIFEST = LEGACY.with_name("invariants-v2.json")
ERRORS = {
    "expected a site object with an optional boolean disabled flag": "invalid_disabled",
    "expected an array of strings": "invalid_label",
}
# Keys with partial coverage in a multi-consumer scenario.
SUBSETS = {"deadline": ["cli"], "diff": ["web", "mcp"], "order": ["mcp"],
           "web_history": ["web"]}


def input_digest(row):
    payload = {key: row[key] for key in ("sites", "checks", "rust") if key in row}
    if "checks" in payload:
        payload["checks"] = sorted(payload["checks"])
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def reviewed_manifest():
    # Freeze this cohort independently of the candidate manifest and probe output.
    rows = json.loads(LEGACY.read_text(), object_pairs_hook=unique_keys)["cases"]
    for row in rows:
        row.update(parent=None, variant=None, reviewed="2026-12-28",
                   label_source="invariants-v1.json#" + row["id"], input_sha256=input_digest(row))
        if row.get("expected") == "reject":
            row["expected"] = {"error": row["id"].replace("-", "_")}
        row.setdefault("expected", {"passed": True})
    return {"suite": "invariants-v2", "cases": rows}


def validate(data):
    ids, inputs = set(), set()
    for row in data["cases"]:
        if row["id"] in ids:
            raise ValueError("duplicate case ID")
        ids.add(row["id"])
        fingerprint = input_digest(row)
        if fingerprint in inputs:
            raise ValueError("duplicate case input")
        inputs.add(fingerprint)
    if json.dumps(data, sort_keys=True) != json.dumps(reviewed_manifest(), sort_keys=True):
        raise ValueError("unreviewed case, expectation, consumer or denominator")
    return data


def read_manifest(path=MANIFEST):
    return validate(json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys))


def rust_case(package, test):
    # cargo test exits successfully even if the named test has disappeared.
    run = subprocess.run(
        ["cargo", "test", "--offline", "--locked", "-p", package, "--lib",
         "--", "--exact", test, "--format=pretty", "--color=never"],
        cwd=ROOT, text=True, stdout=subprocess.PIPE,
    )
    if run.returncode:
        sys.stderr.write(run.stdout)
        run.check_returncode()
    return f"test {test} ... ok" in run.stdout.splitlines()


def metadata_case(sites, expected):
    try:
        counts = summarize({"sites": sites})
    except ValueError as exc:
        # The legacy message for disabled flags also covers non-object rows.
        if not isinstance(sites, list) or any(not isinstance(site, dict) for site in sites):
            return False
        return str(exc) in ERRORS and expected == {"error": ERRORS[str(exc)]}
    return "error" not in expected and all(counts[key] == value for key, value in expected.items())


def evaluate(manifest, checks):
    validate(manifest)
    declared = {key: SUBSETS.get(key, row["consumers"]) for row in manifest["cases"]
                for key in row.get("checks", [])}
    if set(checks) != declared.keys():
        raise ValueError("unknown or missing saved report checks")
    for key, consumers in declared.items():
        if not isinstance(checks[key], dict) or set(checks[key]) != set(consumers) or any(
                type(value) is not bool for value in checks[key].values()):
            raise ValueError(f"missing or invalid consumer for {key}")
    results = []
    for row in manifest["cases"]:
        consumer = row["consumers"][0]
        if "checks" in row:
            observations = {c: [checks[k][c] for k in row["checks"] if c in checks[k]]
                            for c in row["consumers"]}
            status = {c: bool(values) and all(values) for c, values in observations.items()}
        elif "rust" in row:
            status = {consumer: rust_case(consumer, row["rust"])}
        else:
            status = {consumer: metadata_case(row["sites"], row["expected"])}
        results.append({"id": row["id"], "consumers": status, "passed": all(status.values())})
    return {"suite": manifest["suite"], "distinct_scenarios": len(results),
            "generated_variants": 0, "total": len(results),
            "failed": sum(not row["passed"] for row in results),
            "unresolved": 0, "cases": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    manifest = read_manifest()
    binary = args.binary.resolve()
    audit = ROOT / "scripts/audit_saved_reports.py"
    run = subprocess.run([sys.executable, audit, binary, "--check"],
                         stdout=subprocess.PIPE, text=True)
    if run.returncode:
        sys.stderr.write(run.stdout)
        run.check_returncode()
    saved = json.loads(run.stdout, object_pairs_hook=unique_keys)
    result = evaluate(manifest, saved["consumer_checks"])
    result.update(version=saved["version"], manifest_sha256=digest(MANIFEST),
                  saved_probe_sha256=digest(audit))
    print(json.dumps(result, indent=2, sort_keys=True))
    return int(bool(result["failed"]))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"suite": "invariants-v2", "execution_error": str(exc),
                          "unresolved": len(reviewed_manifest()["cases"])}))
        raise SystemExit(1) from exc
