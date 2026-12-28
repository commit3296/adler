#!/usr/bin/env python3
"""Check Cargo's actual archives against the checkout (Python 3.11+).

Build adler-server/web first, then run cargo package --workspace --locked
and python3 scripts/verify_crate_archives.py target/package.
"""

import argparse
from pathlib import Path
import tarfile
import tomllib


ROOT = Path(__file__).resolve().parents[1]
WINDOWS = "x86_64-pc-windows-msvc"


def verify(path: Path, crate: str) -> None:
    expected = {
        name: ROOT / name
        for name in ["LICENSE", "LICENSE-CC-BY-SA-4.0", "NOTICE.md", "README.md"]
    }
    if crate == "adler-core":
        for name in ["data/sites.json", "data/sites_wmn.json", "tests/fixtures/registry_metadata.json"]:
            expected[name] = ROOT / crate / name
    if crate == "adler-server":
        dist = ROOT / crate / "web/dist"
        assets = {
            p.relative_to(ROOT / crate).as_posix(): p
            for p in dist.rglob("*")
            if p.is_file()
        }
        if "web/dist/index.html" not in assets or not any(p.endswith(".js") for p in assets):
            raise ValueError(f"{dist} needs a built Web UI")
        expected.update(assets)

    with tarfile.open(path, "r:gz") as archive:
        prefix = path.stem + "/"
        seen = set()
        for member in archive:
            name = member.name.removeprefix(prefix)
            if not member.name.startswith(prefix) or not member.isfile() or name in seen:
                raise ValueError(f"{path}: unexpected archive entry {member.name}")
            seen.add(name)
            if name.startswith("web/") and name not in expected:
                raise ValueError(f"{path}: unexpected Web file {name}")
            if name in expected and (
                archive.extractfile(member).read() != expected[name].read_bytes()
            ):
                raise ValueError(f"{path}: checkout differs for {name}")
        missing = expected.keys() - seen
        if missing:
            raise ValueError(f"{path}: missing {sorted(missing)}")
        package = tomllib.load(archive.extractfile(prefix + "Cargo.toml"))["package"]
        if package["name"] != crate or path.stem != f"{crate}-{package['version']}":
            raise ValueError(f"{path}: incorrect crate name or version")
        license_id = "MIT AND CC-BY-SA-4.0" if crate == "adler-core" else "MIT"
        if package["license"] != license_id:
            raise ValueError(f"{path}: expected {license_id}")
        if crate == "adler-cli":
            meta = package["metadata"]["binstall"]
            windows = meta.get("overrides", {}).get(WINDOWS, {})
            if meta.get("pkg-fmt") != "tgz" or windows.get("pkg-fmt") != "zip":
                raise ValueError(f"{path}: binstall formats differ from release archives")
        print(f"{path.name} verified ({len(seen)} files)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=ROOT / "target/package")
    args = parser.parse_args()
    workspace = tomllib.loads((ROOT / "Cargo.toml").read_text())["workspace"]
    version = workspace["package"]["version"]
    for crate in workspace["members"]:
        verify(args.directory / f"{crate}-{version}.crate", crate)


if __name__ == "__main__":
    main()
