"""Offline shadow comparison for v0.24. Never publish or write Actions outputs."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import tarfile
import tomllib
import zipfile

from release_archive import unique_fields
from release_gate import MAIN, SHA
from verify_release_set import TARGETS, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench/runtime"))
import paired24
from budget08 import require


REPO = "commit3296/adler"
CRATES = {"adler-core", "adler-server", "adler-mcp", "adler-cli"}
CHECKS = {"fmt + clippy + test": "ci.yml", "Analyze (rust)": "codeql.yml"}
CAMPAIGNS = ("local", "native")


def positive(value):
    return type(value) is int and value > 0


def read_pinned(path, digest):
    require(path.is_file() and not path.is_symlink(), f"missing or invalid {path.name}")
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == digest, f"unreviewed {path.name}")
    return json.loads(raw, object_pairs_hook=unique_fields)


def exact(actual, expected, label):
    # Compare typed JSON. A bool must never count as a successful attempt ID.
    require(json.dumps(actual, sort_keys=True, allow_nan=False) ==
            json.dumps(expected, sort_keys=True, allow_nan=False), f"invalid {label}")


def workflow(row, path, event, sha):
    require(positive(row["run_id"]) and positive(row["attempt"]), "invalid workflow run")
    exact(row, dict(repository=REPO, ref=MAIN, sha=sha, workflow=f".github/workflows/{path}",
                    event=event, conclusion="success", run_id=row["run_id"],
                    attempt=row["attempt"]), path)


def native_archives(root, evidence, sha, version):
    run = evidence["producer"]
    workflow(run, "release.yml", "workflow_dispatch", sha)
    rows = evidence["targets"]
    require(set(rows) == set(TARGETS), "missing or extra platform")
    jobs, artifacts = set(), set()
    for target in TARGETS:
        row = rows[target]
        require(positive(row["attempt"]) and row["attempt"] <= run["attempt"],
                "unexpected target attempt")
        require(positive(row["job_id"]) and row["job_id"] not in jobs and
                positive(row["artifact_id"]) and row["artifact_id"] not in artifacts,
                "invalid or reused job or artifact")
        jobs.add(row["job_id"])
        artifacts.add(row["artifact_id"])
        receipt = paired24.read(root / f"check-{target}.json")
        exact(row, dict(attempt=row["attempt"], job_id=row["job_id"], run_id=run["run_id"],
                        conclusion="success", artifact_id=row["artifact_id"],
                        artifact_name=f"release-{target}", features=TARGETS[target],
                        archive_sha256=receipt["sha256"]), f"producer for {target}")
    # Recompute digests and check the unpacked executable, feature set and rollback receipts.
    verify(root, sha, version)
    return paired24.read(root / f"check-{paired24.TARGET}.json")["binary_sha256"]


def crate_identity(path, name, version, sha):
    # Package content checks against the checkout remain the responsibility
    # of verify_crate_archives.py. Bind those exact inputs to this release.
    with tarfile.open(path, "r:gz") as package:
        def member(key):
            items = [m for m in package if m.name == f"{path.stem}/{key}"]
            require(len(items) == 1 and items[0].isfile(), "missing or duplicate crate metadata")
            return package.extractfile(items[0])

        info = json.load(member(".cargo_vcs_info.json"), object_pairs_hook=unique_fields)
        git = {"sha1": sha}
        # Cargo marks the server package dirty when its ignored Web bundle
        # is generated. The reviewer must check tracked sources and dist/.
        if name == "adler-server" and info["git"].get("dirty") is True:
            git["dirty"] = True
        exact(info, dict(git=git, path_in_vcs=name), "crate source")
        fields = tomllib.load(member("Cargo.toml"))["package"]
        require((fields["name"], fields["version"]) == (name, version), "wrong package")


def replay_q12(directory):
    pin = directory / "manifest.json"
    budget = paired24.replay(pin, directory / "series")
    manifest = paired24.read(pin)
    require(paired24.digest(manifest) == budget["manifest_sha256"], "manifest changed")
    result = dict(run_id=budget["run_id"], manifest_sha256=budget["manifest_sha256"],
                  sha=manifest["commits"]["candidate"],
                  version=manifest["server_identity"]["candidate"]["version"],
                  binary_sha256=manifest["binaries"]["candidate"]["sha256"],
                  historical_misses=budget["historical"]["missed"],
                  production_misses=budget["production"]["missed"])
    return result


def check_evidence(root, args):
    require(SHA.fullmatch(args.main_sha) and SHA.fullmatch(args.docs_sha)
            and args.version == "0.24.0", "expected reviewed stable v0.24.0 and full commits")
    require(positive(args.dispatch_id) and positive(args.attempt), "invalid dispatch")
    approval = read_pinned(root / "approval.json", args.approval_sha256)
    exact(approval, dict(schema=1, approved=True, repository=REPO, ref=MAIN, sha=args.main_sha,
                         version=args.version, docs_sha=args.docs_sha, dispatch_id=args.dispatch_id,
                         attempt=args.attempt, evidence_sha256=approval["evidence_sha256"]), "approval")
    evidence = read_pinned(root / "evidence.json", approval["evidence_sha256"])
    exact(evidence["schema"], 1, "evidence schema")
    require(set(evidence) == {"schema", "checks", "producer", "targets", "docs", "crates", "q12"},
            "unexpected evidence fields")
    checks = dict(CHECKS)
    if args.require_audit:
        checks["cargo audit"] = "audit.yml"
    require(set(evidence["checks"]) == set(checks), "required checks")
    runs = {evidence["producer"]["run_id"], args.dispatch_id}
    for name, path in checks.items():
        check = evidence["checks"][name]
        workflow(check, path, "push", args.main_sha)
        require(check["run_id"] not in runs, "duplicate run")
        runs.add(check["run_id"])
    require(len(runs) == len(checks) + 2, "duplicate producer")
    docs = evidence["docs"]
    require(positive(docs["pages_id"]) and positive(docs["links_id"]), "invalid docs check")
    exact(docs, dict(repository=REPO + "-docs", sha=args.docs_sha, source_sha=args.main_sha,
                     version=args.version, pages_id=docs["pages_id"], pages="success",
                     links_id=docs["links_id"], links="success"), "docs preview")
    packages = evidence["crates"]
    crates = packages["sha256"]
    exact(packages, dict(sha256=crates, tracked_clean=True, contents_verified=True),
          "package verification")
    require(set(crates) == CRATES, "package set")
    for crate in sorted(CRATES):
        path = root / "crates" / f"{crate}-{args.version}.crate"
        require(path.is_file() and not path.is_symlink() and path.stat().st_size
                and paired24.sha(path) == crates[crate], "package digest")
        crate_identity(path, crate, args.version, args.main_sha)
    binary = native_archives(root / "archives", evidence, args.main_sha, args.version)
    campaigns = evidence["q12"]
    require(set(campaigns) == set(CAMPAIGNS), "required Q12 campaigns")
    seen = set()
    for label in CAMPAIGNS:
        result = replay_q12(root / label)
        require(result["run_id"] not in seen, "reused campaign")
        seen.add(result["run_id"])
        expected_binary = binary if label == "native" else campaigns[label]["binary_sha256"]
        expected = dict(run_id=result["run_id"], manifest_sha256=result["manifest_sha256"],
                        binary_sha256=expected_binary, powered=True, isolated=True)
        exact(campaigns[label], expected, f"{label} campaign pin")
        require(result["sha"] == args.main_sha and result["version"] == args.version and
                result["binary_sha256"] == expected_binary, f"{label} build mismatch")
        require(not result["historical_misses"] and not result["production_misses"],
                f"{label} Q12 failed")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    review = commands.add_parser("review")
    review.add_argument("root", type=Path)
    for flag in ("main-sha", "docs-sha", "version", "approval-sha256"):
        review.add_argument("--" + flag, required=True)
    review.add_argument("--dispatch-id", type=int, required=True)
    review.add_argument("--attempt", type=int, required=True)
    review.add_argument("--require-audit", action="store_true")
    review.add_argument("--legacy", choices=("allow", "skip", "block"), required=True)
    replay = commands.add_parser("replay-q12")
    replay.add_argument("directories", nargs="+", type=Path)
    args = parser.parse_args(argv)
    report = dict(schema=1, mode="shadow", action=args.action)
    try:
        if args.action == "review":
            report["legacy"] = args.legacy
            check_evidence(args.root, args)
            report["evidence"] = "pass"
            report["decision"] = args.legacy
        else:
            rows = [replay_q12(path) for path in args.directories]
            report["campaigns"] = rows
            if any(row["historical_misses"] or row["production_misses"] for row in rows):
                raise ValueError("Q12 failed")
            report["decision"] = "replay_only"
    except (ValueError, OSError, TypeError, KeyError, AttributeError, IndexError, OverflowError, EOFError,
            tarfile.TarError, zipfile.BadZipFile) as exc:
        report.update(decision="block", error=str(exc))
    print(json.dumps(report, allow_nan=False, sort_keys=True))
    return int(report["decision"] == "block")


if __name__ == "__main__":
    raise SystemExit(main())
