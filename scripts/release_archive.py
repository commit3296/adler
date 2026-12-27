"""Build a flat cargo-binstall archive and verify it against the build inputs."""

import argparse
from pathlib import Path
import tarfile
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target")
    parser.add_argument("binary", type=Path)
    parser.add_argument("--output-dir", type=Path, default=Path("release-dist"))
    args = parser.parse_args()
    print(build(args.target, args.binary, args.output_dir))
