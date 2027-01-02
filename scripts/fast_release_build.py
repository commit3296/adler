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
INTEL = "x86_64-apple-darwin"
WINDOWS = "x86_64-pc-windows-msvc"
TIMER = ROOT / "scripts/fast_release_rustc.py"
INTEL_UNITS = 4
INTEL_PAIRS = ((1, INTEL_UNITS), (INTEL_UNITS, 1), (1, INTEL_UNITS))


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


def install_timer(root):
    # Avoid /usr/bin/env on macOS. It drops Cargo's DYLD_LIBRARY_PATH, which
    # rust-objcopy needs to load LLVM when stripping the release binary.
    wrapper = root / "time-rustc"
    wrapper.write_bytes(f"#!{sys.executable}\n".encode() + TIMER.read_bytes())
    wrapper.chmod(0o700)
    (root / "cc").symlink_to(wrapper)


def instrument(plan, root, folder, row, env, args):
    folder.mkdir()
    env.update(RUSTC_WORKSPACE_WRAPPER=str(root / "time-rustc"), ADLER_TIMER_DIR=str(folder),
               ADLER_TIMER_LINKER=str(root / "cc"))
    if plan["intel"] == "off":
        args.extend(["--config", 'profile.release.lto="off"'])
    units = row.setdefault("codegen_units", 1)
    if units != 1:
        for package in plan["members"].values():
            args.extend(["--config", f"profile.release.package.{package}.codegen-units={units}"])


def read_timings(folder, row, lto):
    timings = {}
    for name in ("adler", "adler_core", "adler_mcp", "adler_server", "link"):
        event = json.loads((folder / (name + ".json")).read_bytes())
        flags = dict(value.split("=", 1) for value in event.get("flags", []))
        if name != "link" and flags.get("codegen-units") != str(row["codegen_units"]):
            raise ValueError(f"unexpected codegen units for {name}")
        if name == "adler" and flags.get("lto") != lto:
            raise ValueError("unexpected LTO mode")
        timings[name] = event["ns"]
    if not 0 < timings["link"] <= timings["adler"] <= row["cargo_ns"]:
        raise ValueError("invalid nested link timing")
    return timings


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
    if plan.get("brepro"):
        # cargo rustc forwards trailing arguments to adler alone, leaving
        # dependency and build-script invocations unchanged.
        args[1] = "rustc"
        args.extend(["--", "-C", "link-arg=/Brepro"])
        row["link_arg"] = "/Brepro"
    folder = root / (f"pair-{row['pair']}-{row['codegen_units']}" if "pair" in row else mode)
    if plan.get("intel"):
        instrument(plan, root, folder, row, env, args)
    with tempfile.TemporaryFile() as log:
        with phase(row, "cargo"):
            subprocess.run(args, cwd=ROOT, env=env, check=True, stdout=log)
        log.seek(0)
        row.update(inspect_build(log, plan["members"], mode))
    if plan.get("intel"):
        row["timings_ns"] = read_timings(folder, row, plan["intel"])
    row["binary_bytes"] = binary.stat().st_size
    if target.endswith("windows-msvc"):
        row["pe"] = pe_diagnostics(binary)
    row["web_sha256"] = assets(binary)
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


def intel_runtime(plan, root, data, hashes, *, control=False):
    # Import the Unix-only loopback harness solely on the Intel path.
    sys.path.insert(0, str(ROOT / "bench/runtime"))
    try:
        import history08
        import paired24
    finally:
        sys.path.pop(0)

    units = dict(baseline=1, candidate=1 if control else INTEL_UNITS)
    paths = {arm: root / f"adler-{count}" for arm, count in units.items()}
    version = "\n".join(metadata(INTEL, plan["version"], plan["commit"], plan["feature"]))
    expected = {arm: dict(sha256=hashes[count], version=version) for arm, count in units.items()}

    def validate(actual):
        if actual != expected:
            raise ValueError("Intel runtime build changed")

    if any(digest(path) != expected[arm]["sha256"] for arm, path in paths.items()):
        raise ValueError("unexpected Intel binary before execution")
    args = argparse.Namespace(rounds=3, warmup=3, samples=41, checkpoint=None, isolated=False)
    key = "runtime_control" if control else "runtime"
    folder = root / key
    folder.mkdir()
    reads = history08.compare(paths, folder, args, validate=validate,
                              binding=dict(diagnostic=True, commit=plan["commit"], codegen_units=units))
    data[key] = reads
    if (not reads["complete"] or reads["timeouts"] or reads["fixture"] != paired24.FIXTURE
            or reads.get("response_sha256") != paired24.RESPONSES):
        raise ValueError("incomplete or inconsistent Intel runtime trial")
    reads["comparisons"] = [
        paired24.compare(entry["round"], op,
                         {arm: [s["total_ns"] for s in entry["samples"][arm][op]] for arm in units})
        for entry in reads["rounds"] for op in history08.OPERATIONS]


def compare_intel(plan, root, directory, previous, data):
    cold, control = data["builds"]
    if cold["binary_sha256"] != control["binary_sha256"] or control["dependency_misses"]:
        raise ValueError("invalid Intel control")
    hashes = {}
    control.update(pair=1, restore_ns=data["restore_ns"], snapshot_sha256=data["snapshot_sha256"])
    for pair, order in enumerate(INTEL_PAIRS, 1):
        for units in order:
            if pair == 1 and units == 1:
                row = control
            else:
                row = dict(mode="dependencies", pair=pair, codegen_units=units, complete=False,
                           snapshot_sha256=data["snapshot_sha256"])
                data["variants"].append(row)
                shutil.rmtree(root / "target")
                restore(directory / "deps.tar", root, row)
                build(plan, root, "dependencies", previous, row)
            if (row["web_sha256"] != control["web_sha256"] or row["dependency_misses"]
                    or row["dependency_hits"] != control["dependency_hits"]):
                raise ValueError("changed Intel inputs or dependency reuse")
            if pair == 1:
                hashes[units] = row["binary_sha256"]
                shutil.copy2(binary_path(root, INTEL), root / f"adler-{units}")
            elif row["binary_sha256"] != hashes[units]:
                raise ValueError("non-reproducible Intel binary for the same flags")
            row["complete"] = True
            if row is not control:
                print(json.dumps(row), flush=True)
    with phase(data, "runtime"):
        intel_runtime(plan, root, data, hashes)
    # Keep the same separation as consecutive rounds in history08.
    time.sleep(35)
    with phase(data, "runtime_control"):
        intel_runtime(plan, root, data, hashes, control=True)


def stage_arm_trial(directory, root, data):
    """Keep only the verified cold arm64 archive and its receipt for the Q12 comparison."""
    target = "aarch64-apple-darwin"
    cold, warm = data["builds"]
    if (data["target"] != target or data["transport"] != "local"
            or [cold["mode"], warm["mode"]] != ["cold", "dependencies"]
            or not cold["complete"] or not warm["complete"]
            or cold["binary_sha256"] != warm["binary_sha256"]):
        raise ValueError("inconsistent arm64 comparison")
    archive = root / "cold" / f"adler-{target}.tar.gz"
    receipt = root / "cold" / f"check-{target}.json"
    check = json.loads(receipt.read_bytes(), object_pairs_hook=unique_fields)
    hashes = verify_archive(archive, check, target, data["commit"], data["version"])
    if hashes != (cold["archive_sha256"], cold["binary_sha256"]):
        raise ValueError("arm64 timing receipt mismatch")
    out = directory / "arm-trial"
    out.mkdir()
    for path in (archive, receipt):
        shutil.copyfile(path, out / path.name)


def measure_builds(plan, root, directory, previous, data, *, split=False, resume=False):
    if not resume:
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
    modes = ["dependencies", "downloads"] if data["downloads"] else ["dependencies"]
    for mode in modes:
        row = dict(mode=mode, complete=False)
        data["builds"].append(row)
        build(plan, root, mode, previous, row)
        if row["web_sha256"] != data["builds"][0]["web_sha256"]:
            raise ValueError("Web bundle changed between builds")
        row["complete"] = True
        print(json.dumps(row), flush=True)


def compare_windows(plan, root, directory, previous, data):
    # Hold absolute paths constant. Preserve the previous public archive,
    # but share no compiler outputs or Cargo downloads between pairs.
    for name in ("target", "cargo", "cold", "dependencies"):
        shutil.rmtree(root / name)
    (directory / "deps.tar").unlink()
    candidate = dict(complete=False, builds=[], downloads=False)
    data["windows_repro"] = candidate
    measure_builds(dict(plan, brepro=True), root, directory, previous, candidate)
    control, warm = data["builds"]
    for pair in (data, candidate):
        a, b = pair["builds"]
        pair["binary_identical"] = a["binary_sha256"] == b["binary_sha256"]
        if (a["web_sha256"] != control["web_sha256"] or b["dependency_misses"]
                or b["dependency_hits"] != a["dependency_misses"]
                or b["dependency_hits"] != warm["dependency_hits"]):
            raise ValueError("changed Windows inputs or dependency reuse")
    if not candidate["binary_identical"]:
        raise ValueError("non-reproducible Windows binary with /Brepro")
    candidate["complete"] = True


def trial(target, commit, directory, downloads, *, split=False, resume=False, intel=None, windows_repro=False):
    if intel and (target != INTEL or split or resume or downloads):
        raise ValueError("Intel comparisons require local dependency reuse on macOS x64")
    if windows_repro and (target != WINDOWS or split or resume or downloads):
        raise ValueError("Windows comparisons require local dependency reuse on Windows x64")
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
        data["pending"] = False
    else:
        root.mkdir()
        data.update(downloads=downloads, transport="artifact" if split else "local")
    try:
        if intel:
            plan["intel"] = intel
            data.update(intel=intel, variants=[], sdk=output("xcrun", "--show-sdk-version"),
                        cc=output("/usr/bin/cc", "--version"), cpus=os.cpu_count())
            install_timer(root)
        if not resume and transition24(version, target):
            with phase(data, "fetch_previous"):
                subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                                "--proto", "=https", "--proto-redir", "=https", "--retry", "3",
                                "--max-time", "120", "-o", previous,
                                "https://github.com/commit3296/adler/releases/download/v0.23.0/"
                                + previous.name], check=True)
        measure_builds(plan, root, directory, previous, data, split=split, resume=resume)
        if split:
            return
        if windows_repro:
            compare_windows(plan, root, directory, previous, data)
        if intel:
            compare_intel(plan, root, directory, previous, data)
        if os.environ.get("ADLER_STAGE_ARM_TRIAL") == "true":
            stage_arm_trial(directory, root, data)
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
    parser.add_argument("--intel", choices=("thin", "off"))
    parser.add_argument("--windows-repro", action="store_true")
    transport = parser.add_mutually_exclusive_group()
    transport.add_argument("--prepare", action="store_true")
    transport.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    trial(args.target, args.commit, args.output, args.downloads, split=args.prepare, resume=args.resume,
          intel=args.intel, windows_repro=args.windows_repro)
