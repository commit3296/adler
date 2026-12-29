"""Build a flat cargo-binstall archive and verify it against the build inputs."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import zipfile


DOCUMENTS = ("LICENSE", "LICENSE-CC-BY-SA-4.0", "NOTICE.md", "README.md")


def verify(archive, files):
    """Read back each entry without extracting files into the workspace."""
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as package:
            if sorted(package.namelist()) != sorted(files):
                raise ValueError(f"unexpected entries in {archive}")
            for name, source in files.items():
                if package.read(name) != source.read_bytes():
                    raise ValueError(f"invalid contents for {name}")
    else:
        with tarfile.open(archive, "r:gz") as package:
            if sorted(package.getnames()) != sorted(files):
                raise ValueError(f"unexpected entries in {archive}")
            for name, source in files.items():
                member = package.getmember(name)
                if not member.isfile() or (name == "adler" and not member.mode & 0o111):
                    raise ValueError(f"invalid file type or permissions for {name}")
                with package.extractfile(member) as reader:
                    if reader.read() != source.read_bytes():
                        raise ValueError(f"invalid contents for {name}")


def build(target, binary, output_dir, root=Path(".")):
    windows = "-windows-" in target
    files = {"adler.exe" if windows else "adler": binary}
    files.update({name: root / name for name in DOCUMENTS})
    for source in files.values():
        if source.is_symlink() or not source.is_file() or not source.stat().st_size:
            raise ValueError(f"missing, empty or invalid release input {source}")

    output_dir.mkdir(parents=True, exist_ok=True)
    suffix = ".zip" if windows else ".tar.gz"
    archive = output_dir / f"adler-{target}{suffix}"
    if windows:
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as package:
            for name, source in files.items():
                package.write(source, name)
    else:
        with tarfile.open(archive, "w:gz") as package:
            for name, source in files.items():
                package.add(source, name, recursive=False)
    verify(archive, files)
    return archive


def metadata(target, version, commit, features):
    """Build the exact expected CLI banner from trusted checkout inputs."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("expected the full checkout SHA")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-rc\.[1-9][0-9]*)?", version):
        raise ValueError("expected a stable or RC version")
    if features not in ("", "impersonate"):
        raise ValueError("unknown release features")
    return [f"adler {version}", f"commit:   {commit[:12]}", f"target:   {target}",
            f"features: {features or '<default>'}"]


def unique_fields(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate field in archived CLI report")
    return data


def check_reports(installed, root, history):
    command = [installed, "--scans-dir", history, "--report-scan", "sample", "--report-format", "json"]
    private = json.loads(subprocess.check_output(command, cwd=root, timeout=30),
                         object_pairs_hook=unique_fields)
    execution = dict(selected=100, excluded=None, completed=1, unresolved=0,
                     cancelled=0, unreturned=99, status="incomplete")
    # JSON distinguishes false from 0 and true from 1, unlike Python equality.
    if (private.get("schema_version") != 6
            or json.dumps(private.get("execution"), sort_keys=True) != json.dumps(execution, sort_keys=True)):
        raise ValueError("unexpected archived CLI execution counts or schema")
    public = json.loads(subprocess.check_output([*command, "--redacted"], cwd=root, timeout=30),
                        object_pairs_hook=unique_fields)
    expected = dict(total=1, found=1, not_found=0, uncertain=0, redacted=True, replayable=False)
    if json.dumps(public, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError("unexpected archived CLI redaction")


def check_coverage(installed, root):
    """Check the bundled, offline rank preview in each native executable."""
    raw = subprocess.check_output(
        [installed, "--coverage", "--format", "json", "--top", "50"], cwd=root, timeout=30,
    )
    preview = json.loads(raw, object_pairs_hook=unique_fields)
    counts = ("schema_version", "top", "listed", "ranked", "unranked", "above_top",
              "policy_blocked", "eligible_ceiling")
    if (not isinstance(preview, dict)
            or any(type(preview.get(key)) is not int or preview[key] < 0 for key in counts)
            or preview["schema_version"] != 2 or preview["top"] != 50
            or preview.get("catalog") != "combined" or preview.get("lineage") != "bundled"
            or not preview["listed"] or not preview["unranked"]
            or preview["ranked"] != preview["listed"] + preview["above_top"]
            or preview["listed"] != preview["policy_blocked"] + preview["eligible_ceiling"]):
        raise ValueError("unexpected archived CLI coverage")


def binary_bytes(archive):
    """Require exactly the flat cargo-binstall payload before reading the executable."""
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as package:
            if sorted(package.namelist()) != sorted(("adler.exe", *DOCUMENTS)):
                raise ValueError("unexpected ZIP entries")
            return package.read("adler.exe")
    with tarfile.open(archive, "r:gz") as package:
        if sorted(package.getnames()) != sorted(("adler", *DOCUMENTS)):
            raise ValueError("unexpected tar entries")
        if any(not member.isfile() for member in package.getmembers()) or not package.getmember("adler").mode & 0o111:
            raise ValueError("unexpected tar permissions or file type")
        with package.extractfile("adler") as reader:
            return reader.read()


def smoke(archive, binary, expected_version=None):
    """Exercise only our just-built executable, after rechecking the extracted bytes."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        data = binary_bytes(archive)
        installed = root / ("adler.exe" if archive.suffix == ".zip" else "adler")
        if data != binary.read_bytes():
            raise ValueError("archive binary changed before smoke test")
        installed.write_bytes(data)
        installed.chmod(0o755)
        if expected_version is not None:
            actual = subprocess.check_output(
                [installed, "--version"], cwd=root, timeout=30,
            ).decode("utf-8").splitlines()
            if actual != expected_version:
                raise ValueError(f"unexpected archived CLI metadata: {actual!r}, expected {expected_version!r}")
            check_coverage(installed, root)
        history = root / "history"
        history.mkdir()
        fixture = {
            "schema_version": 5, "scan_id": "sample", "username": "fixture",
            "site_count": 100, "created_at_ms": 1000, "elapsed_ms": 1,
            "summary": {"found": 9, "not_found": 0, "uncertain": 0},
            "outcomes": [{"site": "Example", "url": "https://example.invalid/fixture",
                          "kind": "found", "elapsed_ms": 1, "evidence": []}],
        }
        original = json.dumps(fixture).encode()
        path = history / "sample.json"
        path.write_bytes(original)
        check_reports(installed, root, history)
        if path.read_bytes() != original:
            raise ValueError("archived CLI modified its input")
        return hashlib.sha256(data).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target")
    parser.add_argument("binary", type=Path)
    parser.add_argument("--output-dir", type=Path, default=Path("release-dist"))
    parser.add_argument("--smoke", action="store_true", help="run the packaged CLI on a native runner")
    parser.add_argument("--expect-version", help="stable or RC workspace version")
    parser.add_argument("--expect-commit", help="full SHA of the checked-out review or release commit")
    parser.add_argument("--features", choices=("", "impersonate"), default="")
    parser.add_argument("--receipt", type=Path, help="record verified native archive and build inputs")
    args = parser.parse_args()
    expected_version = None
    if args.expect_version or args.expect_commit or args.receipt or args.features:
        if not (args.smoke and args.expect_version and args.expect_commit):
            parser.error("metadata checks require --smoke, --expect-version and --expect-commit")
        expected_version = metadata(args.target, args.expect_version, args.expect_commit, args.features)
    archive = build(args.target, args.binary, args.output_dir)
    if args.smoke:
        binary_digest = smoke(archive, args.binary, expected_version)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        print(digest, archive, file=sys.stderr)
        if args.receipt:
            receipt = dict(commit=args.expect_commit, version=args.expect_version, target=args.target,
                           features=args.features or "<default>", archive=archive.name, sha256=digest,
                           binary_sha256=binary_digest, coverage_schema=2,
                           unpacked_version_checked=True, redacted_report_checked=True,
                           incomplete_report_checked=True, report_schema=6)
            args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(archive)
