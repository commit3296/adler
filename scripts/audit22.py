"""Compare published v0.21.0 with candidate expectations using isolated local inputs."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import audit22_cache
from audit_saved_reports import record, write

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs/evidence/v0.22.0"
sys.path.insert(0, str(EVIDENCE))
from catalog_scope import web_names

DIGEST = "647488794dc26fcca27f5675d67d8a7fe32a754e538236ab17cc6c0d6bac9cf9"
RECEIPT = EVIDENCE / "stage01/baseline.json"


def expect(actual, expected):
    if actual != expected:
        raise ValueError(f"expected {expected!r}, got {actual!r}")


def history(run, root, candidate):
    folder = root / "history"
    folder.mkdir()
    path = folder / "case.json"
    results = {}
    clean = record("case", 2000)
    for name, changes in {
        "complete": {}, "epoch": dict(created_at_ms=0),
        "undated": dict(created_at_ms=0, undated=True),
        "zero": dict(site_count=0), "partial": dict(site_count=100),
        "wrong_summary": dict(summary=record("case", 2000, kind="not_found")["summary"]),
    }.items():
        write(folder, "case", dict(clean, **changes))
        before = path.read_bytes()
        preview = run("--scans-dir", folder, "--cleanup-preview", "history")
        count = json.loads(preview.stdout)["locations"][0]["candidates"]
        expect(count, int(not candidate or name in ("complete", "epoch")))
        expect(path.read_bytes(), before)
        results[name] = count

    write(folder, "old", record("old", 1000))
    for kinds in [("found",), ("found", "not_found"), ("not_found", "found")]:
        raw = json.dumps(clean).replace('"kind": "found"', ", ".join(f'"kind": "{k}"' for k in kinds))
        path.write_bytes(raw.encode())
        reject = candidate and len(kinds) > 1
        report = run("--scans-dir", folder, "--report-scan", "case", "--report-format", "json",
                     code=2 if reject else 0)
        expect(path.read_bytes(), raw.encode())
        if reject:
            expect(report.stdout, "")
            expect("invalid saved scan JSON" in report.stderr, True)
        else:
            expect(json.loads(report.stdout)["summary"][kinds[-1]], 1)
        results["_then_".join(kinds)] = "rejected" if reject else kinds[-1]
    def revision(letter):
        return dict(site_id="base-" + "a" * 24, rule_revision=letter * 64)

    clean["outcomes"][0]["provenance"] = revision("a")
    write(folder, "case", clean)
    for order in ("a", "b", "ab", "ba"):
        prior = record("old", 1000)
        prior["outcomes"] = [dict(prior["outcomes"][0], provenance=revision(k)) for k in order]
        prior["site_count"] = prior["summary"]["found"] = len(order)
        write(folder, "old", prior)
        report = run("--scans-dir", folder, "--report-scan", "case", "--report-format", "json")
        issues = [i["kind"] for i in json.loads(report.stdout).get("integrity", {}).get("issues", [])]
        expected = ["rule_changed"] if order.startswith("b") else []
        expect(issues, ["ambiguous_prior"] if candidate and len(order) > 1 else expected)
        results["prior_" + order] = issues
    return results


def scope(binary, root, env, run):
    cases = {"single": ([], ["Allowed"]), "restricted": (["--nsfw"], ["Allowed", "Hidden"]),
             "filtered": (["--tag", "public"], ["Allowed"]),
             "empty": (["--only", "Absent"], []), "disabled": (["--only", "Parked"], [])}
    for name, (flags, expected) in cases.items():
        rows = [dict(name="Allowed", tags=["public"])]
        if name != "single":
            rows.extend([dict(name="Hidden", tags=["nsfw"]),
                         dict(name="Parked", disabled=True, disabled_reason="fixture")])
        for row in rows:
            row.update(url="http://127.0.0.1:1/" + row["name"] + "/{username}",
                       signals=[dict(kind="status_found", codes=[200])])
        args = ["--sites", write(root, "sites", dict(sites=rows)), *flags]
        cli = run(*args, "--list-sites", code=0 if expected else 2)
        expect(sorted(cli.stdout.splitlines()), expected)
        expect(sorted(web_names([binary, *args], root, env)), expected)
        for transport in [["--mcp"], ["--mcp-http", "127.0.0.1:0"]]:
            rejected = run(*transport, *args, code=2)
            expect(rejected.stdout, "")
            expect("--sites" in rejected.stderr, True)
    for flags in ([], ["--no-wmn"]):
        cli = run(*flags, "--list-sites").stdout.splitlines()
        expect(sorted(web_names([binary, *flags], root, env)), sorted(cli))
    return sorted(cases)


def baseline(binary, run):
    version = run("--version").stdout.splitlines()
    expect([line.split() for line in version], [["adler", "0.21.0"], ["commit:", "9c74fe829fe2"],
                                                ["target:", "aarch64-apple-darwin"], ["features:", "impersonate"]])
    scope_report = json.loads(run(EVIDENCE / "catalog_scope.py", binary, python=True).stdout)
    expect(scope_report, json.loads((EVIDENCE / "scope-v0.21.0.json").read_bytes()))
    legacy = json.loads(run(ROOT / "scripts/audit22_legacy.py", binary, python=True).stdout)
    return dict(suite="integrity-v0.22.0-stage01", as_of="2026-12-29", binary_sha256=DIGEST,
                source="9c74fe829fe28e458b1ece1ad9bcd42f5d514952", version=version,
                rustc="1.101.0 (4fe83d837 2026-12-22)", scope=scope_report, legacy=legacy,
                inputs=fixture_hashes())


def fixture_hashes():
    inputs = ["scripts/audit22.py", "scripts/audit22_cache.py", "scripts/audit22_legacy.py",
              "scripts/audit_saved_reports.py", "docs/evidence/v0.22.0/catalog_scope.py",
              "docs/evidence/v0.22.0/scope-v0.21.0.json", "bench/registry-quality/cohort06.json",
              "docs/evidence/v0.21.0/stage06.json", "docs/evidence/v0.21.0/stage07/candidate.json"]
    return {name: sha256((ROOT / name).read_bytes()).hexdigest() for name in inputs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--baseline", action="store_true", help="require the published macOS arm64 executable")
    parser.add_argument("--check", action="store_true", help="compare baseline bytes with the frozen receipt")
    args = parser.parse_args()
    if args.check and not args.baseline:
        parser.error("--check requires --baseline")
    binary = args.binary.resolve(strict=True)
    if args.baseline:
        expect(sha256(binary.read_bytes()).hexdigest(), DIGEST)
    else:
        expect(fixture_hashes(), json.loads(RECEIPT.read_bytes())["inputs"])
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        env = dict(HOME=tmp, XDG_CACHE_HOME=tmp, XDG_CONFIG_HOME=tmp, PATH=os.defpath,
                   NO_PROXY="127.0.0.1", ALL_PROXY="http://127.0.0.1:1", PYTHONDONTWRITEBYTECODE="1")

        def run(*argv, code=0, python=False):
            cmd = [sys.executable, "-I", "-B"] if python else [binary]
            result = subprocess.run([*cmd, *argv], env=env, cwd=root, text=True, capture_output=True,
                                    stdin=subprocess.DEVNULL, timeout=120 if python else 20)
            if result.returncode != code:
                raise RuntimeError(f"{argv}: exit {result.returncode}, expected {code}: {result.stderr}")
            return result

        data = baseline(binary, run) if args.baseline else dict(scope=scope(binary, root, env, run))
        data["history"] = history(run, root, not args.baseline)
        data["cache"] = audit22_cache.audit(binary, candidate=not args.baseline)
    payload = json.dumps(data, sort_keys=True, indent=2) + "\n"
    if args.check and RECEIPT.read_bytes() != payload.encode():
        raise ValueError("baseline drift, compare output with the archived receipt")
    print(payload, end="")


if __name__ == "__main__":
    main()
