"""Check receipts and archive bytes from one five-platform native rehearsal."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import tomllib

from release_archive import binary_bytes, metadata, unique_fields


TARGETS = {
    "x86_64-unknown-linux-gnu": "impersonate",
    "aarch64-unknown-linux-gnu": "<default>",
    "x86_64-apple-darwin": "impersonate",
    "aarch64-apple-darwin": "impersonate",
    "x86_64-pc-windows-msvc": "impersonate",
}


# Public v0.23.0 release assets. The earlier Actions rehearsal produced different archive bytes.
PREVIOUS_ARCHIVES = {
    "x86_64-unknown-linux-gnu": "aef7ee054d9d149358f362c11e9a94c61cb77e1684b35ed1a9b7c08e9996284c",
    "aarch64-unknown-linux-gnu": "bf82987f02bd9b04e4d95ab56c435f99c5e2921edc79fcb0552f435ff710c8bf",
    "x86_64-apple-darwin": "c31ce3500a86aa24d602219c9ae6f86018c74d35a22b3542d1c900f6312443fb",
    "aarch64-apple-darwin": "d7d03e328e5c70d81109da9695ad319a3f6c3f9d4420592e4353c8916b2c04d4",
    "x86_64-pc-windows-msvc": "cbc77c451f5fbb68bd8db134c8315c21ec463d1931b4b38a762e577606f71caf",
}


def transition24(version, target):
    if version != "0.24.0" and not version.startswith("0.24.0-rc."):
        return None
    return dict(previous_version="0.23.0", previous_archive_sha256=PREVIOUS_ARCHIVES[target],
                manifest_restore_checked=True, retention_checked=True,
                native_writers_checked=2, client_parity=["cli", "http", "mcp_stdio", "mcp_http"])


def verify_archive(archive, actual, target, commit, version, *, require_upgrade=True):
    features = TARGETS[target]
    metadata(target, version, commit, "" if features == "<default>" else features)
    suffix = ".zip" if "-windows-" in target else ".tar.gz"
    if archive.name != f"adler-{target}{suffix}" or archive.is_symlink() or not archive.is_file():
        raise ValueError(f"unexpected native archive for {target}")
    digest = sha256(archive.read_bytes()).hexdigest()
    if not isinstance(actual, dict) or actual.get("sha256") != digest:
        raise ValueError(f"native archive receipt mismatch for {target}")
    binary = binary_bytes(archive)
    if not binary:
        raise ValueError(f"empty executable for {target}")
    binary_digest = sha256(binary).hexdigest()
    expected = dict(commit=commit, version=version, target=target, features=features,
                    archive=archive.name, sha256=digest, unpacked_version_checked=True,
                    binary_sha256=binary_digest, coverage_schema=2,
                    redacted_report_checked=True, incomplete_report_checked=True, report_schema=6)
    if require_upgrade and (upgrade := transition24(version, target)):
        expected["upgrade"] = upgrade
    if json.dumps(actual, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError(f"native archive receipt mismatch for {target}")
    return digest, binary_digest


def verify(directory, commit, version):
    checksums = []
    inputs = set()
    binaries = set()
    for target in TARGETS:
        suffix = ".zip" if "-windows-" in target else ".tar.gz"
        archive = directory / f"adler-{target}{suffix}"
        receipt = directory / f"check-{target}.json"
        inputs.update((archive, receipt))
        if (archive.is_symlink() or receipt.is_symlink() or not archive.stat().st_size
                or not archive.is_file() or not receipt.stat().st_size or not receipt.is_file()):
            raise ValueError(f"invalid inputs for {target}")
        actual = json.loads(receipt.read_bytes(), object_pairs_hook=unique_fields)
        digest, binary_digest = verify_archive(archive, actual, target, commit, version)
        if binary_digest in binaries:
            raise ValueError(f"reused executable for {target}")
        binaries.add(binary_digest)
        checksums.append(f"{digest}  {archive.name}")
    if set(directory.iterdir()) != inputs:
        raise ValueError("unexpected files in native archive set")
    return checksums


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    manifest = Path(__file__).resolve().parents[1] / "Cargo.toml"
    version = tomllib.loads(manifest.read_text(encoding="utf-8"))["workspace"]["package"]["version"]
    print(*verify(args.directory, args.commit, version), sep="\n")
