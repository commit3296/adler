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
PACKAGE_URL = "{ repo }/releases/download/v{ version }/adler-{ target }{ archive-suffix }"


def verify_dependencies(path, source, manifest, lock, members, version):
    # Cargo rewrites path dependencies to registry requirements at packaging.
    # An old requirement can still resolve successfully against crates.io.
    required = source.get("dependencies", {}).keys() & members
    packaged = {
        name: dep.get("version")
        for name, dep in manifest.get("dependencies", {}).items()
        if name in members
    }
    if packaged != dict.fromkeys(required, version):
        raise ValueError(f"{path}: expected workspace dependencies at {version}, got {packaged}")
    locked = [(p["name"], p["version"]) for p in lock["package"] if p["name"] in members]
    missing = (required | {manifest["package"]["name"]}) - {name for name, _ in locked}
    if missing or any(v != version for _, v in locked):
        raise ValueError(f"{path}: invalid workspace versions in Cargo.lock, got {locked}")


def verify(path: Path, crate: str) -> None:
    workspace = tomllib.loads((ROOT / "Cargo.toml").read_text())["workspace"]
    members = set(workspace["members"])
    version = workspace["package"]["version"]
    expected = {
        name: ROOT / name
        for name in ["LICENSE", "LICENSE-CC-BY-SA-4.0", "NOTICE.md", "README.md"]
    }
    expected["Cargo.toml.orig"] = ROOT / crate / "Cargo.toml"
    if crate == "adler-core":
        for name in [
            "data/sherlock.reviewed.json", "data/sites.json", "data/sites_wmn.json",
            "data/sites.provenance.json", "data/sites_wmn.provenance.json",
            "tests/fixtures/registry_metadata.json",
            "examples/coverage.rs", "examples/read_report.rs",
        ]:
            expected[name] = ROOT / crate / name
    if crate == "adler-mcp":
        for name in ["examples/probe_config.py", "examples/probe_http.py", "examples/probe_stdio.py"]:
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
        missing = (expected.keys() | {"Cargo.toml", "Cargo.lock"}) - seen
        if missing:
            raise ValueError(f"{path}: missing {sorted(missing)}")
        manifest = tomllib.load(archive.extractfile(prefix + "Cargo.toml"))
        package = manifest["package"]
        if package["name"] != crate or package["version"] != version or path.stem != f"{crate}-{version}":
            raise ValueError(f"{path}: incorrect crate name or version")
        if package.get("rust-version") != workspace["package"]["rust-version"]:
            raise ValueError(f"{path}: incorrect minimum Rust version")

        source = tomllib.loads(expected["Cargo.toml.orig"].read_text())
        lock = tomllib.load(archive.extractfile(prefix + "Cargo.lock"))
        verify_dependencies(path, source, manifest, lock, members, version)

        license_id = "MIT AND CC-BY-SA-4.0" if crate == "adler-core" else "MIT"
        if package["license"] != license_id:
            raise ValueError(f"{path}: expected {license_id}")
        if crate == "adler-cli":
            meta = package["metadata"]["binstall"]
            windows = meta.get("overrides", {}).get(WINDOWS, {})
            if meta.get("pkg-fmt") != "tgz" or windows.get("pkg-fmt") != "zip":
                raise ValueError(f"{path}: binstall formats differ from release archives")
            for config in (meta, meta | windows):
                if config.get("pkg-url") != PACKAGE_URL or config.get("bin-dir") != "adler{ binary-ext }":
                    raise ValueError(f"{path}: binstall paths differ from release archives")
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
