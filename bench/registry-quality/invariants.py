"""Run the versioned offline invariant suite, separate from vote labels."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from compare import ROOT, unique_keys
from metadata import FIELDS, summarize
from snapshot import digest

MANIFEST = Path(__file__).with_name("invariants-v1.json")


def read_manifest(path=MANIFEST):
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    if data.get("suite") != "invariants-v1" or not data.get("cases"):
        raise ValueError("expected nonempty invariants-v1")
    ids, checks = set(), set()
    for row in data["cases"]:
        key = row.get("id")
        if not isinstance(key, str) or not key or key in ids:
            raise ValueError(f"missing or duplicate case ID {key!r}")
        ids.add(key)
        consumers = row["consumers"]
        if set(row) == {"id", "checks", "consumers"}:
            if not consumers or set(consumers) - {"cli", "web", "mcp"} or not row["checks"]:
                raise ValueError(f"invalid saved report case {key}")
            for check in row["checks"]:
                if check in checks:
                    raise ValueError(f"duplicate check {check}")
                checks.add(check)
        elif set(row) == {"id", "rust", "consumers"}:
            if consumers not in (["adler-core"], ["adler-server"]) or not row["rust"]:
                raise ValueError(f"invalid Rust case {key}")
        elif set(row) == {"id", "sites", "consumers", "expected"}:
            expected = row["expected"]
            if consumers != ["metadata"] or (expected != "reject" and (
                not isinstance(expected, dict) or not expected or expected.keys() - set(FIELDS)
                or any(type(v) is not int or v < 0 for v in expected.values())
            )):
                raise ValueError(f"invalid metadata case {key}")
        else:
            raise ValueError(f"unknown case shape {key}")
    return data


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
    except ValueError:
        return expected == "reject"
    return expected != "reject" and all(counts[key] == value for key, value in expected.items())


def evaluate(manifest, checks):
    declared = {name for row in manifest["cases"] for name in row.get("checks", [])}
    if set(checks) != declared:
        raise ValueError(f"undeclared or missing saved report checks: {sorted(set(checks) ^ declared)}")
    results = []
    for row in manifest["cases"]:
        if "checks" in row:
            passed = all(checks[key] is True for key in row["checks"])
        elif "rust" in row:
            passed = rust_case(row["consumers"][0], row["rust"])
        else:
            passed = metadata_case(row["sites"], row["expected"])
        results.append({"id": row["id"], "consumers": row["consumers"], "passed": passed})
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
    result = evaluate(manifest, saved["checks"])
    result.update(version=saved["version"], manifest_sha256=digest(MANIFEST),
                  saved_probe_sha256=digest(audit))
    print(json.dumps(result, indent=2, sort_keys=True))
    return int(bool(result["failed"]))


if __name__ == "__main__":
    raise SystemExit(main())
