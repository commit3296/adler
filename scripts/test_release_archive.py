"""Offline fixtures for release_archive.py. Run python3 scripts/test_release_archive.py."""

import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import release_archive


PRIVATE = (b'{"schema_version":6,"execution":{"selected":100,"excluded":null,"completed":1,'
           b'"cancelled":0,"unresolved":0,"unreturned":99,"status":"incomplete"}}')
REDACTED = b'{"total":1,"found":1,"not_found":0,"uncertain":0,"redacted":true,"replayable":false}'
COVERAGE = (b'{"schema_version":2,"catalog":"combined","lineage":"bundled","top":50,'
            b'"listed":40,"ranked":40,"unranked":2165,"above_top":0,"policy_blocked":1,"eligible_ceiling":39}')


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
                run.side_effect = [PRIVATE, REDACTED]
                release_archive.smoke(archive, self.binary)
                self.assertNotIn("--redacted", run.call_args_list[0].args[0])
                self.assertIn("--redacted", run.call_args.args[0])
                self.assertFalse(run.call_args.args[0][0].exists())
                run.side_effect = [PRIVATE, b'{"username":"fixture"}']
                with self.assertRaisesRegex(ValueError, "unexpected archived CLI"):
                    release_archive.smoke(archive, self.binary)

    @patch("release_archive.subprocess.check_output")
    def test_incomplete_counts_and_redaction_fail_closed(self, run):
        archive = self.build("x86_64-pc-windows-msvc")
        for private, public in [
            (PRIVATE.replace(b'":6', b'":5'), REDACTED),
            (PRIVATE.replace(b'99', b'0'), REDACTED),
            (PRIVATE.replace(b'incomplete', b'finished'), REDACTED),
            (PRIVATE.replace(b'"completed":1', b'"completed":true'), REDACTED),
            (PRIVATE, REDACTED.replace(b'true', b'1')),
            (PRIVATE, REDACTED.replace(b'{', b'{"total":1,')),
            (PRIVATE, REDACTED.replace(b'{', b'{"execution":{},')),
        ]:
            with self.subTest(private=private, public=public), self.assertRaises(ValueError):
                run.side_effect = [private, public]
                release_archive.smoke(archive, self.binary)

    @patch("release_archive.subprocess.check_output")
    def test_unpacked_version_for_rc_and_stable(self, run):
        commit = "0123456789abcdef" * 2 + "01234567"
        for target, version, features in [
            ("aarch64-unknown-linux-gnu", "0.22.0-rc.1", ""),
            ("x86_64-pc-windows-msvc", "0.22.0", "impersonate"),
        ]:
            with self.subTest(target=target):
                expected = release_archive.metadata(target, version, commit, features)
                banner = (f"adler {version}\r\ncommit:   0123456789ab\r\n"
                          f"target:   {target}\r\nfeatures: {features or '<default>'}\r\n")
                run.reset_mock()
                run.side_effect = [banner.encode(), COVERAGE, PRIVATE, REDACTED]
                release_archive.smoke(self.build(target), self.binary, expected)
                executable, flag = run.call_args_list[0].args[0]
                self.assertEqual(flag, "--version")
                self.assertNotEqual(executable, self.binary)
                self.assertEqual(executable, run.call_args_list[1].args[0][0])
                self.assertEqual(run.call_args_list[1].args[0][1:], ["--coverage", "--format", "json", "--top", "50"])
                self.assertFalse(executable.exists())

    @patch("release_archive.subprocess.check_output")
    def test_stale_or_inconsistent_rank_preview(self, run):
        for invalid in (
            COVERAGE.replace(b'":2,', b'":1,'),
            COVERAGE.replace(b'"ranked":40', b'"ranked":41'),
            COVERAGE.replace(b'"policy_blocked":1', b'"policy_blocked":true'),
            COVERAGE.replace(b'39', b'40'),
            COVERAGE.replace(b'bundled', b'custom'),
        ):
            run.return_value = invalid
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "coverage"):
                release_archive.check_coverage(self.binary, self.root)

    @patch("release_archive.subprocess.check_output")
    def test_reject_wrong_unpacked_metadata_before_report(self, run):
        target = "x86_64-pc-windows-msvc"
        archive = self.build(target)
        expected = release_archive.metadata(target, "0.21.0-rc.1", "a" * 40, "impersonate")
        for index in range(4):
            changed = expected.copy()
            changed[index] += "x"
            run.return_value = "\n".join(changed).encode()
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, "metadata"):
                release_archive.smoke(archive, self.binary, expected)
        self.assertEqual(run.call_count, 4)

    def test_invalid_build_inputs(self):
        for version, commit, features in [
            ("0.21.0", "a" * 12, ""),
            ("0.21.0-rc", "a" * 40, ""),
            ("0.21.0", "a" * 40, "unexpected"),
        ]:
            with self.subTest(version=version), self.assertRaises(ValueError):
                release_archive.metadata("aarch64-apple-darwin", version, commit, features)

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
