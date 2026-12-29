"""Offline rejection and version-boundary tests for the v0.23 rollback rehearsal."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import audit_rollback23 as rehearsal


class Rollback23Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.binary = self.root / "fixture"
        self.binary.write_bytes(b"fictional")
        self.pin = rehearsal.digest(self.binary)
        self.sha = "1" * 40
        self.versions = ("adler 0.23.0-rc.1", "adler 0.23.0")

    def test_wrong_hash_and_partial_revision_never_execute(self):
        with patch.object(rehearsal.subprocess, "check_output") as command:
            for pin, sha in (("0" * 64, self.sha), (self.pin, self.sha[:12])):
                with self.assertRaises(ValueError):
                    rehearsal.verify_build(self.binary, pin, sha, self.versions)
            command.assert_not_called()

    def test_only_registered_versions_target_and_feature(self):
        with patch.object(rehearsal.subprocess, "check_output") as command:
            for version in self.versions:
                output = (f"{version}\ncommit:   {self.sha[:12]}\ntarget:   aarch64-apple-darwin\n"
                          "features: impersonate\n")
                command.return_value = output
                self.assertEqual(rehearsal.verify_build(self.binary, self.pin, self.sha, self.versions)
                                 ["version"], version)
                for old, new in ((version, "adler 0.23.0-rc.10"), (self.sha[:12], "a" * 12),
                                 ("impersonate", "<default>"), ("aarch64", "x86_64")):
                    command.return_value = output.replace(old, new)
                    with self.subTest(old=old), self.assertRaises(ValueError):
                        rehearsal.verify_build(self.binary, self.pin, self.sha, self.versions)

    def test_missing_pin_or_revision_cannot_use_preview_fallback(self):
        for pin, revision in ((self.pin, None), (None, self.sha), ("", "")):
            with self.assertRaises(ValueError):
                rehearsal.audit(self.binary, self.binary, self.root, pin, revision)

    def test_docs_require_matching_release_and_no_draft(self):
        release = "v0.22.0.json"
        for directory in ("public", "dist"):
            folder = self.root / directory / "quality"
            folder.mkdir(parents=True)
            (folder / release).write_bytes(self.binary.read_bytes())
        expected = dict(tag="v0.22.0", sha256=self.pin)
        with patch.object(rehearsal, "load", return_value=dict(fallback=expected)):
            self.assertEqual(rehearsal.verify_docs(self.root), self.pin)
            for path in (folder / "v0.23.0-preview.json", folder / release):
                path.write_bytes(b"unapproved")
                with self.assertRaises(ValueError):
                    rehearsal.verify_docs(self.root)
                path.unlink()
