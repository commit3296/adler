"""Emit a quality snapshot for the checkout or a trusted release tag."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib

from compare import COUNTS, load, unique_keys, validate_cases, validate_metadata, validate_provenance

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SUITE = Path("adler-core/src/synthetic_quality.rs")
REPLAY_TAG = "v0.19.0"
REPLAY_COMMIT = "87049b581c632a9fe3b59576fb975593b509e74b"
REPLAY_SHA256 = "3739aaaa71b36630e31eb58a0dfa34b1b3270550f6a82278b09b1e82c692fd1a"


RELEASES = {
    REPLAY_TAG: (REPLAY_COMMIT, REPLAY_SHA256),
    "v0.20.0": ("72f9beee36b4ce1162c39bd1f0f09349b3608275",
                "f908b4da3ec30513cecf9a4ab1c58252a0e8a771ec4fc437a20ec841d9da1af8"),
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tagged_source(tag, directory, *, replay=False):
    """Extract a release and install the current suite only in common-harness mode."""
    if not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise ValueError("expected a local release tag like v0.17.0")
    commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}"],
        text=True, cwd=ROOT,
    ).strip()
    if replay and (tag not in RELEASES or commit != RELEASES[tag][0]):
        raise ValueError("historical replay requires the pinned release commit")
    with tempfile.TemporaryFile() as archive:
        subprocess.run(["git", "archive", commit], stdout=archive, cwd=ROOT, check=True)
        archive.seek(0)
        subprocess.run(["tar", "-xf", "-"], stdin=archive, cwd=directory, check=True)
    if replay:
        return commit
    if not (directory / SUITE).exists():
        with (directory / SUITE.with_name("lib.rs")).open("a", encoding="utf-8") as lib:
            lib.write("\n#[cfg(test)]\nmod synthetic_quality;\n")
    shutil.copyfile(ROOT / SUITE, directory / SUITE)
    return commit


def parse_report(stdout):
    rows = [line.removeprefix("QUALITY_JSON=") for line in stdout.splitlines()
            if line.startswith("QUALITY_JSON=")]
    if len(rows) != 1:
        raise ValueError(f"expected one synthetic report, received {len(rows)}")
    data = json.loads(rows[0], object_pairs_hook=unique_keys)
    if not isinstance(data, dict) or any(
        type(data.get(k)) is not int or data[k] < 0 for k in COUNTS
    ):
        raise ValueError("invalid synthetic counts")
    counts = {k: data[k] for k in COUNTS}
    if data.get("suite") != "votes-v1" or data.get("total") != sum(counts.values()):
        raise ValueError("invalid synthetic suite or total")
    validate_cases(data.get("cases"), counts)
    return counts, data["cases"]


def snapshot(source, tag=None, commit=None):
    version = tomllib.loads((source / "Cargo.toml").read_text())["workspace"]["package"]["version"]
    if tag and tag != f"v{version}":
        raise ValueError("release tag and workspace version disagree")
    data = source / "adler-core/data"
    metadata = subprocess.check_output(
        [sys.executable, HERE / "metadata.py", "--data-dir", data], text=True,
    )
    # Never reuse compiled working-tree code when measuring a release.
    env = os.environ.copy()
    if tag:
        env["CARGO_TARGET_DIR"] = str(source / "target")
    result = subprocess.run(
        ["cargo", "test", "--locked", "--offline", "-p", "adler-core", "--lib",
         "synthetic_quality::synthetic_vote_report", "--", "--nocapture", "--format=terse"],
        cwd=source, text=True, stdout=subprocess.PIPE,
        env=env,
    )
    if result.returncode:
        sys.stderr.write(result.stdout)
        result.check_returncode()
    counts, cases = parse_report(result.stdout)
    report = {
        "version": tag or f"v{version} (working tree)",
        "release_commit": commit,
        "suite_sha256": digest(source / SUITE),
        "metadata_script_sha256": digest(HERE / "metadata.py"),
        "input_sha256": {name: digest(data / name) for name in ("sites.json", "sites_wmn.json")},
        "synthetic": counts,
        "cases": cases,
        "metadata": json.loads(metadata),
    }
    validate_metadata(report["metadata"])
    validate_provenance(report)
    return report


def replay_release(source, tag, commit):
    # Use the archived Python modules and Rust test unmodified. Only the
    # explicitly pinned release is supported by this invocation protocol.
    if (tag not in RELEASES or commit != RELEASES[tag][0]):
        raise ValueError("unknown replay revision")
    baseline = HERE / "history" / f"{tag}.json"
    if digest(baseline) != RELEASES[tag][1]:
        raise ValueError("historical artifact digest mismatch")
    expected = load(baseline)
    command = [sys.executable, "-I", "-c", r"""
import json, pathlib, sys
sys.path.insert(0, "bench/registry-quality")
import snapshot
report = snapshot.snapshot(pathlib.Path.cwd(), sys.argv[1], sys.argv[2])
sys.stdout.buffer.write(json.dumps(report, sort_keys=True, indent=2, allow_nan=False).encode() + b"\n")
""", tag, commit]
    # The archived validator reads tag objects. Supply only the repository
    # location, keeping all source paths and build outputs in the archive.
    git_dir = subprocess.check_output(["git", "rev-parse", "--absolute-git-dir"],
                                      cwd=ROOT, text=True).strip()
    for _ in range(2):
        payload = subprocess.check_output(command, cwd=source, env=dict(os.environ, GIT_DIR=git_dir))
        if hashlib.sha256(payload).hexdigest() != RELEASES[tag][1]:
            raise ValueError("historical replay differs from reviewed artifact")
    return expected


def receipt(source, report, mode):
    """Keep invocation details separate from the canonical votes-v1 artifact."""
    replay = mode == "historical-replay"
    harness = source / "bench/registry-quality" if replay else HERE
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    dirty = subprocess.check_output(["git", "status", "--porcelain", "--",
                                    "adler-core", "Cargo.toml", "Cargo.lock",
                                    "bench/registry-quality"], cwd=ROOT)
    rustc = subprocess.check_output(["rustc", "-vV"], cwd=source, text=True)
    host = next(line.split()[1] for line in rustc.splitlines() if line.startswith("host:"))
    return {
        "schema_version": 1,
        "mode": mode,
        "source_revision": report["release_commit"] or head,
        "harness_revision": report["release_commit"] if replay else head,
        "working_tree_changes": bool(dirty) and not replay,
        "harness_sha256": {name: digest(harness / name)
                           for name in ("snapshot.py", "metadata.py", "compare.py")},
        "lockfile_sha256": digest(source / "Cargo.lock"),
        "input_sha256": report["input_sha256"],
        "suite": "votes-v1",
        "suite_sha256": report["suite_sha256"],
        "case_ids": sorted(row["id"] for row in report["cases"]),
        "features": ["default"],
        "target": os.environ.get("CARGO_BUILD_TARGET", host),
        "toolchain": {"rustc": rustc.strip(), "python": sys.version.split()[0],
                      "cargo": subprocess.check_output(["cargo", "-V"], text=True,
                                                       cwd=source).strip()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--tag", help="measure a trusted release with the checkout harness")
    mode.add_argument("--replay", choices=list(RELEASES), help="repeat the pinned historical run twice")
    parser.add_argument("--receipt", type=Path, help="write a separate provenance record")
    args = parser.parse_args()
    tag = args.tag or args.replay
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) if tag else ROOT
        commit = tagged_source(tag, source, replay=bool(args.replay)) if tag else None
        if args.replay:
            report = replay_release(source, tag, commit)
            measurement = "historical-replay"
        else:
            report = snapshot(source, tag, commit)
            measurement = "common-harness" if tag else "working-tree"
        payload = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
        if args.receipt:
            details = receipt(source, report, measurement)
            details["report_sha256"] = hashlib.sha256(payload.encode()).hexdigest()
            args.receipt.write_text(json.dumps(details, indent=2, sort_keys=True) + "\n",
                                    encoding="utf-8")
        sys.stdout.buffer.write(payload.encode())


if __name__ == "__main__":
    main()
