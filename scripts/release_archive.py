"""Build a flat cargo-binstall archive and verify it against the build inputs."""

import argparse
import hashlib
import json
from pathlib import Path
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


def smoke(archive, binary):
    """Exercise only our just-built executable, after rechecking the extracted bytes."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as package:
                data = package.read("adler.exe")
            installed = root / "adler.exe"
        else:
            with tarfile.open(archive, "r:gz") as package:
                with package.extractfile("adler") as reader:
                    data = reader.read()
            installed = root / "adler"
        if data != binary.read_bytes():
            raise ValueError("archive binary changed before smoke test")
        installed.write_bytes(data)
        installed.chmod(0o755)
        history = root / "history"
        history.mkdir()
        fixture = {
            "schema_version": 5, "scan_id": "sample", "username": "fixture",
            "site_count": 1, "created_at_ms": 1000, "elapsed_ms": 1,
            "summary": {"found": 9, "not_found": 0, "uncertain": 0},
            "outcomes": [{"site": "Example", "url": "https://example.invalid/fixture",
                          "kind": "found", "elapsed_ms": 1, "evidence": []}],
        }
        original = json.dumps(fixture).encode()
        path = history / "sample.json"
        path.write_bytes(original)
        output = subprocess.check_output(
            [installed, "--scans-dir", history, "--report-scan", "sample",
             "--report-format", "json", "--redacted"], cwd=root, timeout=30,
        )
        expected = dict(total=1, found=1, not_found=0, uncertain=0,
                        redacted=True, replayable=False)
        if json.loads(output) != expected or path.read_bytes() != original:
            raise ValueError("unexpected archived CLI report or input mutation")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target")
    parser.add_argument("binary", type=Path)
    parser.add_argument("--output-dir", type=Path, default=Path("release-dist"))
    parser.add_argument("--smoke", action="store_true", help="run the packaged CLI on a native runner")
    args = parser.parse_args()
    archive = build(args.target, args.binary, args.output_dir)
    if args.smoke:
        smoke(archive, args.binary)
        print(hashlib.sha256(archive.read_bytes()).hexdigest(), archive, file=sys.stderr)
    print(archive)
