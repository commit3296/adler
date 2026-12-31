"""Stage the pinned v0.23 server test from a trusted local build for Fast Release trials."""
import argparse
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time

from budget08 import require
import paired24 as paired


def toolchain():
    lines = subprocess.check_output(["rustc", "-vV"], text=True).splitlines()
    return dict(line.split(": ", 1) for line in lines if ": " in line)


def restore(manifest, digest, source, destination):
    """Check staged bytes before executing them. Never reuse the candidate or its verdict."""
    pin = paired.read(manifest)
    require(paired.digest(pin) == digest, "untrusted manifest digest")
    paired.validate(pin)
    require(pin["machine"] == paired.measure.machine(), "host changed")
    info = pin["server_identity"]["baseline"]
    rust = toolchain()
    require((rust["host"], rust["commit-hash"], rust["release"]) ==
            (paired.TARGET, info["compiler"], info["rustc"]), "toolchain changed")
    destination.mkdir(mode=0o700)
    with TemporaryDirectory(dir=destination) as tmp:
        work = Path(tmp)
        binary = work / "baseline"
        log = work / "baseline.log"
        shutil.copyfile(source, binary)
        shutil.copyfile(Path(str(source) + ".log"), log)
        require(paired.sha(log) == info["log_sha256"], "Cargo log changed")
        require(paired.save08.build_info(binary) == pin["builds"]["baseline"], "build changed")
        binary.chmod(0o500)
        require(paired.server_identity(binary) == info, "server identity changed")
        log.rename(destination / log.name)
        binary.rename(destination / binary.name)
    return destination / binary.name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("digest", help="canonical digest from an independent trusted record")
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path, help="new directory in a trusted workspace")
    args = parser.parse_args()
    start = time.monotonic()
    print(restore(**vars(args)))
    print(f"Staged baseline in {time.monotonic() - start:.3f} s. Freeze both arms before sampling.")


if __name__ == "__main__":
    main()
