"""Synthetic receipts for the native release gate. Never executes a binary."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from verify_release_set import verify


class ReleaseSetTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.commit = "f" * 40
        self.version = "0.22.0-rc.1"
        self.expected = []
        for target in ("x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu",
                       "x86_64-apple-darwin", "aarch64-apple-darwin", "x86_64-pc-windows-msvc"):
            suffix = ".zip" if target.endswith("msvc") else ".tar.gz"
            archive = self.root / f"adler-{target}{suffix}"
            archive.write_bytes(target.encode())
            digest = sha256(target.encode()).hexdigest()
            self.expected.append(f"{digest}  {archive.name}")
            receipt = dict(commit=self.commit, version=self.version, target=target,
                           features="<default>" if target == "aarch64-unknown-linux-gnu" else "impersonate",
                           archive=archive.name, sha256=digest, unpacked_version_checked=True,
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

    def test_stale_or_incomplete_receipts(self):
        path = self.root / "check-aarch64-unknown-linux-gnu.json"
        original = json.loads(path.read_bytes())
        for key, wrong in dict(features="impersonate", commit="a" * 40, version="0.22.0",
                               report_schema=5, unpacked_version_checked=False,
                               redacted_report_checked=False, incomplete_report_checked=1).items():
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "receipt mismatch"):
                path.write_text(json.dumps({**original, key: wrong}))
                self.check()


if __name__ == "__main__":
    unittest.main()
