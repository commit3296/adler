"""Synthetic receipts for the native release gate. Never executes a binary."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from release_archive import DOCUMENTS, build
from verify_release_set import verify


class ReleaseSetTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.inputs = Path(directory.name)
        self.root = self.inputs / "archives"
        for name in DOCUMENTS:
            (self.inputs / name).write_text(name)
        self.binary = self.inputs / "adler"
        self.commit = "f" * 40
        self.version = "0.23.0-rc.1"
        self.expected = []
        for target in ("x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu",
                       "x86_64-apple-darwin", "aarch64-apple-darwin", "x86_64-pc-windows-msvc"):
            self.binary.write_bytes(target.encode())
            self.binary.chmod(0o755)
            archive = build(target, self.binary, self.root, self.inputs)
            digest = sha256(archive.read_bytes()).hexdigest()
            self.expected.append(f"{digest}  {archive.name}")
            receipt = dict(commit=self.commit, version=self.version, target=target,
                           features="<default>" if target == "aarch64-unknown-linux-gnu" else "impersonate",
                           archive=archive.name, sha256=digest, binary_sha256=sha256(target.encode()).hexdigest(),
                           unpacked_version_checked=True, coverage_schema=2,
                           redacted_report_checked=True, incomplete_report_checked=True, report_schema=6)
            (self.root / f"check-{target}.json").write_text(json.dumps(receipt))

    def check(self):
        return verify(self.root, self.commit, self.version)

    def test_all_native_artifacts(self):
        self.assertCountEqual(self.check(), self.expected)

    def test_changed_bytes(self):
        next(self.root.glob("*.zip")).write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "receipt mismatch"):
            self.check()

    def test_missing_platform(self):
        next(self.root.glob("*.json")).unlink()
        with self.assertRaises(FileNotFoundError):
            self.check()

    def test_stale_files(self):
        (self.root / "old.tar.gz").write_bytes(b"stale")
        with self.assertRaisesRegex(ValueError, "unexpected files"):
            self.check()

    def test_distinct_binaries_across_platforms(self):
        target = "x86_64-pc-windows-msvc"
        self.binary.write_bytes(b"aarch64-apple-darwin")
        archive = build(target, self.binary, self.root, self.inputs)
        path = self.root / f"check-{target}.json"
        data = json.loads(path.read_bytes())
        data.update(sha256=sha256(archive.read_bytes()).hexdigest(),
                    binary_sha256=sha256(self.binary.read_bytes()).hexdigest())
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "reused executable"):
            self.check()

    def test_stale_or_incomplete_receipts(self):
        path = self.root / "check-aarch64-unknown-linux-gnu.json"
        original = json.loads(path.read_bytes())
        for key, wrong in dict(features="impersonate", commit="a" * 40, version="0.22.0",
                               report_schema=5, coverage_schema=1, binary_sha256="1" * 64,
                               unpacked_version_checked=False,
                               redacted_report_checked=False, incomplete_report_checked=1).items():
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "receipt mismatch"):
                path.write_text(json.dumps({**original, key: wrong}))
                self.check()


if __name__ == "__main__":
    unittest.main()
