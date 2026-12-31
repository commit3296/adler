"""Time native Cargo builds with job-local dependency reuse. Diagnostic only."""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib

from audit_rollback24 import audit
from release_archive import metadata, unique_fields
from verify_release_set import TARGETS, transition24, verify_archive

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "adler-server/web/dist"


def output(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def banner(target, commit, version, checkout, compiler):
    if commit != checkout:
        raise ValueError("checkout differs from the expected commit")
    if f"host: {target}" not in compiler.splitlines():
        raise ValueError("native target required")
    feature = "" if TARGETS[target] == "<default>" else TARGETS[target]
    metadata(target, version, commit, feature)
    return feature


def assets(binary, folder=WEB):
    data = binary.read_bytes()
    result = {}
    for path in sorted(folder.rglob("*")):
        if path.is_file():
            contents = path.read_bytes()
            if not contents or contents not in data:
                raise ValueError("missing embedded Web bytes")
            result[path.relative_to(folder).as_posix()] = hashlib.sha256(contents).hexdigest()
    if "index.html" not in result or not any(name.endswith(".js") for name in result):
        raise ValueError("missing Web bundle")
    return result


def inspect_build(log, members, mode):
    """Reject an accidental no-op build or an untested dependency cache."""
    built = set()
    hits = misses = 0
    for line in log:
        event = json.loads(line)
        if event["reason"] != "compiler-artifact":
            continue
        if event["package_id"] in members:
            if event["fresh"]:
                raise ValueError("workspace artifact was reused")
            if "custom-build" not in event["target"]["kind"]:
                built.add(event["package_id"])
        elif event["fresh"]:
            hits += 1
        else:
            misses += 1
    if built != set(members) or not hits + misses:
        raise ValueError("incomplete Cargo output")
    if bool(hits) != (mode == "dependencies"):
        raise ValueError("unexpected dependency reuse")
    return dict(workspace_rebuilt=len(built), dependency_hits=hits, dependency_misses=misses)


@contextmanager
def phase(row, name):
    start = time.monotonic_ns()
    try:
        yield
    finally:
        row[name + "_ns"] = time.monotonic_ns() - start


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pe_diagnostics(binary):
    """Compare PE headers and section bytes. Never replace the raw receipt hash."""
    data = binary.read_bytes()
    if len(data) < 64 or data[:2] != b"MZ":
        raise ValueError("invalid DOS header")
    pe = struct.unpack_from("<I", data, 60)[0]
    if pe + 24 > len(data) or data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("invalid PE header")
    count, timestamp = struct.unpack_from("<HI", data, pe + 6)
    optional = struct.unpack_from("<H", data, pe + 20)[0]
    first = pe + 24 + optional
    if not 1 <= count <= 96 or first + count * 40 > len(data):
        raise ValueError("invalid PE sections")
    sections = []
    for offset in range(first, first + 40 * count, 40):
        size, start = struct.unpack_from("<II", data, offset + 16)
        if start + size > len(data):
            raise ValueError("truncated PE section")
        name = data[offset:offset+8].rstrip(b"\0").decode("ascii", "replace")
        sections.append(dict(name=name, size=size, sha256=hashlib.sha256(data[start:start+size]).hexdigest()))
    # This digest answers exactly one question: did anything except the four
    # COFF timestamp bytes change? No bytes on disk are modified.
    other = hashlib.sha256(data[:pe+8] + data[pe+12:]).hexdigest()
    return dict(coff_timestamp=timestamp, outside_timestamp_sha256=other, sections=sections)


def prepare(plan, root, directory, row):
    packages = [arg for name in plan["members"].values() for arg in ("-p", name)]
    with phase(row, "clean"):
        subprocess.run(["cargo", "clean", "--locked", "--release", "--target", plan["target"],
                        *packages], check=True, env=cargo_env(root), cwd=ROOT)
    if binary_path(root, plan["target"]).exists():
        raise ValueError("workspace binary survived clean")
    archive = directory / "deps.tar"
    with phase(row, "save"):
        with tarfile.open(archive, "x") as package:
            package.add(root / "target", arcname="target")
        row["snapshot_sha256"] = digest(archive)
    row["snapshot_bytes"] = archive.stat().st_size
    shutil.rmtree(root / "target")


def restore(archive, destination, row):
    with phase(row, "restore"):
        if archive.is_symlink() or digest(archive) != row["snapshot_sha256"]:
            raise ValueError("dependency snapshot changed")
        if (destination / "target").exists():
            raise ValueError("nonempty restore target")
        with tarfile.open(archive, "r:") as package:
            # Even a locally built dependency may have written a link.
            if any(m.name.split("/")[0] != "target" for m in package):
                raise ValueError("unexpected snapshot contents")
            package.extractall(destination, filter="data")


def cargo_env(root):
    return dict(os.environ, CARGO_TARGET_DIR=str(root / "target"), CARGO_HOME=str(root / "cargo"),
                CARGO_INCREMENTAL="0", RUSTC_WRAPPER="", RUSTC_WORKSPACE_WRAPPER="")


def binary_path(root, target):
    return root / "target" / target / "release" / ("adler.exe" if "-windows-" in target else "adler")


def build(plan, root, mode, previous, row):
    target = plan["target"]
    feature = plan["feature"]
    binary = binary_path(root, target)
    env = cargo_env(root)
    if mode == "downloads":
        shutil.rmtree(root / "target")
    args = ["cargo", "build", "--locked", "--release", "--target", target, "--package",
            "adler-cli", "--bin", "adler", "--message-format=json-render-diagnostics"]
    if feature:
        args.extend(["--features", feature])
    if mode != "cold":
        args.append("--offline")
    with tempfile.TemporaryFile() as log:
        with phase(row, "cargo"):
            subprocess.run(args, cwd=ROOT, env=env, check=True, stdout=log)
        log.seek(0)
        row.update(inspect_build(log, plan["members"], mode))
    row["binary_bytes"] = binary.stat().st_size
    if target.endswith("windows-msvc"):
        row["pe"] = pe_diagnostics(binary)
    row["web_sha256"] = assets(binary)
    folder = root / mode
    receipt = folder / f"check-{target}.json"
    with phase(row, "archive_smoke"):
        subprocess.run([sys.executable, "-B", "scripts/release_archive.py", target, binary,
                        "--output-dir", folder, "--smoke", "--expect-version", plan["version"],
                        "--expect-commit", plan["commit"], "--features", feature,
                        "--receipt", receipt], cwd=ROOT, check=True)
    archive = folder / previous.name
    if transition24(plan["version"], target):
        with phase(row, "rollback"):
            audit(previous, archive, receipt, target, plan["commit"], plan["version"])
    with phase(row, "verify"):
        record = json.loads(receipt.read_bytes(), object_pairs_hook=unique_fields)
        row["archive_sha256"], row["binary_sha256"] = verify_archive(
            archive, record, target, plan["commit"], plan["version"])


def trial(target, commit, directory, downloads, *, split=False, resume=False):
    if not resume:
        directory.mkdir()
    workspace = json.loads(output("cargo", "metadata", "--locked", "--no-deps", "--format-version", "1"))
    members = {p["id"]: p["name"] for p in workspace["packages"] if p["id"] in workspace["workspace_members"]}
    version = tomllib.loads((ROOT / "Cargo.toml").read_text(encoding="utf-8"))["workspace"]["package"]["version"]
    compiler = output("rustc", "-vV")
    feature = banner(target, commit, version, output("git", "rev-parse", "HEAD"), compiler)
    data = dict(schema=1, diagnostic=True, complete=False, target=target, version=version, commit=commit,
                compiler=compiler, cargo=output("cargo", "-V"), feature=feature, profile="release",
                lock_sha256=hashlib.sha256((ROOT / "Cargo.lock").read_bytes()).hexdigest(),
                environment={key: os.environ.get(key) for key in (
                    "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "ImageOS", "ImageVersion", "RUNNER_ARCH")},
                builds=[])
    plan = dict(data, members=members)
    receipt = directory / "trial.json"
    root = directory.resolve() / "scratch"
    suffix = ".zip" if "-windows-" in target else ".tar.gz"
    previous = root / f"adler-{target}{suffix}"
    if resume:
        saved = json.loads(receipt.read_bytes(), object_pairs_hook=unique_fields)
        if (any(saved[key] != value for key, value in data.items() if key != "builds")
                or saved.get("pending") is not True):
            raise ValueError("different or incomplete producer")
        data = saved
        downloads = data["downloads"]
        data["pending"] = False
    else:
        root.mkdir()
        data.update(downloads=downloads, transport="artifact" if split else "local")
    try:
        if not resume:
            if transition24(version, target):
                with phase(data, "fetch_previous"):
                    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                                    "--proto", "=https", "--proto-redir", "=https", "--retry", "3",
                                    "--max-time", "120", "-o", previous,
                                    "https://github.com/commit3296/adler/releases/download/v0.23.0/"
                                    + previous.name], check=True)
            cold = dict(mode="cold", complete=False)
            data["builds"].append(cold)
            build(plan, root, "cold", previous, cold)
            cold["complete"] = True
            print(json.dumps(cold), flush=True)
            prepare(plan, root, directory, data)
            if split:
                data["pending"] = True
                return
        restore(directory / ("returned/deps.tar" if resume else "deps.tar"), root, data)
        modes = ["dependencies", "downloads"] if downloads else ["dependencies"]
        for mode in modes:
            row = dict(mode=mode, complete=False)
            data["builds"].append(row)
            build(plan, root, mode, previous, row)
            if row["web_sha256"] != data["builds"][0]["web_sha256"]:
                raise ValueError("Web bundle changed between builds")
            row["complete"] = True
            print(json.dumps(row), flush=True)
        data["complete"] = True
    finally:
        receipt.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        if not data.get("pending"):
            shutil.rmtree(root)
            (directory / "deps.tar").unlink(missing_ok=True)
            if resume:
                (directory / "returned/deps.tar").unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=TARGETS)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--downloads", action="store_true")
    transport = parser.add_mutually_exclusive_group()
    transport.add_argument("--prepare", action="store_true")
    transport.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    trial(args.target, args.commit, args.output, args.downloads, split=args.prepare, resume=args.resume)
