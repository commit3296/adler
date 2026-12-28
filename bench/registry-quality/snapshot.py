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

from compare import COUNTS, unique_keys, validate_cases

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SUITE = Path("adler-core/src/synthetic_quality.rs")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tagged_source(tag, directory):
    """Install just the new test module in a disposable copy of the tagged tree."""
    if not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise ValueError("expected a local release tag like v0.17.0")
    commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}"],
        text=True, cwd=ROOT,
    ).strip()
    with tempfile.TemporaryFile() as archive:
        subprocess.run(["git", "archive", commit], stdout=archive, cwd=ROOT, check=True)
        archive.seek(0)
        subprocess.run(["tar", "-xf", "-"], stdin=archive, cwd=directory, check=True)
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
    return {
        "version": tag or f"v{version} (working tree)",
        "release_commit": commit,
        "suite_sha256": digest(source / SUITE),
        "metadata_script_sha256": digest(HERE / "metadata.py"),
        "input_sha256": {name: digest(data / name) for name in ("sites.json", "sites_wmn.json")},
        "synthetic": counts,
        "cases": cases,
        "metadata": json.loads(metadata),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", help="trusted local release tag with dependencies already cached")
    args = parser.parse_args()
    if args.tag:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)
            commit = tagged_source(args.tag, source)
            report = snapshot(source, args.tag, commit)
    else:
        report = snapshot(ROOT)
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
