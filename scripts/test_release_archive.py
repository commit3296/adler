"""Offline fixtures for release_archive.py. Run python3 scripts/test_release_archive.py."""

import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import release_archive


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.binary = self.root / "sample"
        self.binary.write_bytes(b"binary")
        self.binary.chmod(0o755)
        for name in ("LICENSE", "LICENSE-CC-BY-SA-4.0", "NOTICE.md", "README.md"):
            (self.root / name).write_text(name)

    def build(self, target):
        return release_archive.build(target, self.binary, self.root / "dist", self.root)

    @unittest.skipIf(os.name == "nt", "requires Unix file modes")
    def test_flat_unix_archive(self):
        path = self.build("aarch64-apple-darwin")
        self.assertEqual(path.name, "adler-aarch64-apple-darwin.tar.gz")
        with tarfile.open(path) as archive:
            self.assertCountEqual(archive.getnames(), [
                "adler", "LICENSE", "LICENSE-CC-BY-SA-4.0", "NOTICE.md", "README.md",
            ])

    def test_windows_archive_and_modified_bytes(self):
        path = self.build("x86_64-pc-windows-msvc")
        self.assertEqual(path.name, "adler-x86_64-pc-windows-msvc.zip")
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(archive.read("adler.exe"), b"binary")
        self.binary.write_bytes(b"changed")
        files = {name: self.root / name for name in release_archive.DOCUMENTS}
        with self.assertRaisesRegex(ValueError, "invalid contents"):
            release_archive.verify(path, {"adler.exe": self.binary, **files})

    def test_smoke_checks_redacted_summary_for_both_archive_types(self):
        for target in ("aarch64-apple-darwin", "x86_64-pc-windows-msvc"):
            with self.subTest(target=target), patch("release_archive.subprocess.check_output") as run:
                archive = self.build(target)
                run.return_value = (b'{"total":1,"found":1,"not_found":0,"uncertain":0,'
                                    b'"redacted":true,"replayable":false}')
                release_archive.smoke(archive, self.binary)
                self.assertIn("--redacted", run.call_args.args[0])
                self.assertFalse(run.call_args.args[0][0].exists())
                run.return_value = b'{"username":"fixture"}'
                with self.assertRaisesRegex(ValueError, "unexpected archived CLI"):
                    release_archive.smoke(archive, self.binary)

    def test_smoke_rejects_changed_binary_before_execution(self):
        path = self.build("x86_64-pc-windows-msvc")
        self.binary.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed before smoke"):
            release_archive.smoke(path, self.binary)

    def test_empty_notice(self):
        (self.root / "NOTICE.md").write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "NOTICE.md"):
            self.build("x86_64-unknown-linux-gnu")

    @unittest.skipIf(os.name == "nt", "requires Unix file modes")
    def test_unix_binary_requires_execute_permission(self):
        self.binary.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "permissions"):
            self.build("aarch64-unknown-linux-gnu")


if __name__ == "__main__":
    unittest.main()
