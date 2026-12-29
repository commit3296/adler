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


def verify(directory, commit, version):
    checksums = []
    inputs = set()
    binaries = set()
    for target, features in TARGETS.items():
        metadata(target, version, commit, "" if features == "<default>" else features)
        suffix = ".zip" if "-windows-" in target else ".tar.gz"
        archive = directory / f"adler-{target}{suffix}"
        receipt = directory / f"check-{target}.json"
        inputs.update((archive, receipt))
        if (archive.is_symlink() or receipt.is_symlink() or not archive.stat().st_size
                or not archive.is_file() or not receipt.stat().st_size or not receipt.is_file()):
            raise ValueError(f"invalid inputs for {target}")
        digest = sha256(archive.read_bytes()).hexdigest()
        actual = json.loads(receipt.read_bytes(), object_pairs_hook=unique_fields)
        if not isinstance(actual, dict) or actual.get("sha256") != digest:
            raise ValueError(f"native archive receipt mismatch for {target}")
        binary = binary_bytes(archive)
        binary_digest = sha256(binary).hexdigest()
        if not binary or binary_digest in binaries:
            raise ValueError(f"empty or reused executable for {target}")
        binaries.add(binary_digest)
        expected = dict(commit=commit, version=version, target=target, features=features,
                        archive=archive.name, sha256=digest, unpacked_version_checked=True,
                        binary_sha256=binary_digest, coverage_schema=2,
                        redacted_report_checked=True, incomplete_report_checked=True, report_schema=6)
        if json.dumps(actual, sort_keys=True) != json.dumps(expected, sort_keys=True):
            raise ValueError(f"native archive receipt mismatch for {target}")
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
