"""Exercise Cargo's normalized release metadata without invoking Cargo or the network."""

from io import BytesIO
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import verify_crate_archives as crates


class CrateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.enterContext(patch.object(crates, "ROOT", root))
        (root / "Cargo.toml").write_text("""
[workspace]
members = ["adler-cli", "adler-core"]
[workspace.package]
version = "0.19.0-rc.1"
rust-version = "1.88"
""")
        self.files = {name: name for name in ("LICENSE", "LICENSE-CC-BY-SA-4.0", "NOTICE.md", "README.md")}
        for name, value in self.files.items():
            (root / name).write_text(value)
        self.files["Cargo.toml.orig"] = """
[dependencies]
adler-core = { path = "../adler-core", version = "0.19.0-rc.1" }
"""
        (root / "adler-cli").mkdir()
        (root / "adler-cli/Cargo.toml").write_text(self.files["Cargo.toml.orig"])
        self.files["Cargo.toml"] = """
[package]
name = "adler-cli"
version = "0.19.0-rc.1"
rust-version = "1.88"
license = "MIT"
[dependencies.adler-core]
version = "0.19.0-rc.1"
[package.metadata.binstall]
pkg-fmt = "tgz"
pkg-url = "{ repo }/releases/download/v{ version }/adler-{ target }{ archive-suffix }"
bin-dir = "adler{ binary-ext }"
[package.metadata.binstall.overrides.x86_64-pc-windows-msvc]
pkg-fmt = "zip"
"""
        self.files["Cargo.lock"] = """
[[package]]
name = "adler-cli"
version = "0.19.0-rc.1"
[[package]]
name = "adler-core"
version = "0.19.0-rc.1"
"""
        self.path = root / "adler-cli-0.19.0-rc.1.crate"

    def verify(self):
        with tarfile.open(self.path, "w:gz") as archive:
            for name, value in self.files.items():
                entry = tarfile.TarInfo(f"{self.path.stem}/{name}")
                data = value.encode()
                entry.size = len(data)
                archive.addfile(entry, BytesIO(data))
        crates.verify(self.path, "adler-cli")

    def test_candidate(self):
        with patch("builtins.print"):
            self.verify()

    def test_minimum_rust_version(self):
        self.files["Cargo.toml"] = self.files["Cargo.toml"].replace("1.88", "1.89")
        with self.assertRaisesRegex(ValueError, "minimum Rust version"):
            self.verify()

    def test_registry_dependency_behind_candidate(self):
        self.files["Cargo.toml"] = self.files["Cargo.toml"].replace(
            '[dependencies.adler-core]\nversion = "0.19.0-rc.1"', '[dependencies.adler-core]\nversion = "0.18.0"'
        )
        with self.assertRaisesRegex(ValueError, "workspace dependencies"):
            self.verify()

    def test_lockfile_includes_previous_release(self):
        self.files["Cargo.lock"] += '[[package]]\nname = "adler-core"\nversion = "0.18.0"\n'
        with self.assertRaisesRegex(ValueError, "Cargo.lock"):
            self.verify()

    def test_missing_lockfile(self):
        del self.files["Cargo.lock"]
        with self.assertRaisesRegex(ValueError, "missing.*Cargo.lock"):
            self.verify()

    def test_binstall_archive_and_binary_names(self):
        original = self.files["Cargo.toml"]
        for old in ("adler-{ target }", "adler{ binary-ext }"):
            with self.subTest(old=old), self.assertRaisesRegex(ValueError, "binstall paths"):
                self.files["Cargo.toml"] = original.replace(old, "wrong")
                self.verify()

    def test_windows_binstall_override(self):
        self.files["Cargo.toml"] += 'bin-dir = "adler"\n'
        with self.assertRaisesRegex(ValueError, "binstall paths"):
            self.verify()


if __name__ == "__main__":
    unittest.main()
