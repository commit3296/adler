"""Offline fixtures for native upgrade checks. No untrusted executable is launched."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import audit_rollback24 as audit
from release_archive import DOCUMENTS, build, metadata
from verify_release_set import PREVIOUS_ARCHIVES, TARGETS, transition24, verify


class NativeUpgradeTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.release = self.root / "release"
        self.binary = self.root / "adler"
        for name in DOCUMENTS:
            (self.root / name).write_text(name)
        self.version = "0.24.0-rc.1"
        self.commit = "1" * 40
        self.target = "aarch64-apple-darwin"
        for target, features in TARGETS.items():
            self.binary.write_bytes(target.encode())
            self.binary.chmod(0o755)
            archive = build(target, self.binary, self.release, self.root)
            record = dict(commit=self.commit, version=self.version, target=target, features=features,
                          archive=archive.name, sha256=audit.digest(archive),
                          binary_sha256=audit.digest(self.binary), coverage_schema=2,
                          unpacked_version_checked=True, redacted_report_checked=True,
                          incomplete_report_checked=True, report_schema=6,
                          upgrade=transition24(self.version, target))
            receipt = self.release / f"check-{target}.json"
            receipt.write_text(json.dumps(record))
            if target == self.target:
                self.candidate, self.receipt = archive, receipt
        self.binary.write_bytes(b"previous")
        self.previous = build(self.target, self.binary, self.root / "previous", self.root)

    def run_audit(self, revision=None):
        return audit.audit(self.previous, self.candidate, self.receipt, self.target,
                           revision or self.commit, self.version)

    def test_all_five_platforms_require_rollback_only_for_this_transition(self):
        self.assertEqual(set(PREVIOUS_ARCHIVES), set(TARGETS))
        self.assertEqual(len(set(PREVIOUS_ARCHIVES.values())), 5)
        self.assertEqual(len(verify(self.release, self.commit, self.version)), 5)
        for target in TARGETS:
            self.assertEqual(transition24("0.24.0", target), transition24(self.version, target))
            self.assertIsNone(transition24("0.23.0", target))
            self.assertIsNone(transition24("0.25.0-rc.1", target))
            path = self.release / f"check-{target}.json"
            record = audit.load(path)
            for change in (dict(manifest_restore_checked=1), dict(previous_archive_sha256="a" * 64),
                           dict(retention_checked=False), dict(client_parity=["cli"])):
                broken = dict(record, upgrade={**record["upgrade"], **change})
                path.write_text(json.dumps(broken))
                with self.subTest(target=target, change=change), self.assertRaises(ValueError):
                    verify(self.release, self.commit, self.version)
            path.write_text(json.dumps(record))

    @patch("audit_rollback24.subprocess.check_output")
    def test_wrong_revision_or_archive_rejected_before_install(self, command):
        with self.assertRaises(ValueError):
            self.run_audit(self.commit[:12] + "2" * 28)
        with self.assertRaisesRegex(ValueError, "unreviewed archive"):
            self.run_audit()
        self.candidate.write_bytes(b"broken")
        with self.assertRaises(ValueError):
            self.run_audit()
        command.assert_not_called()

    @patch("audit_rollback24.check_history")
    @patch("audit_rollback24.subprocess.check_output")
    def test_only_check_with_exact_executables_and_invalidate_failed_rerun(self, command, history):
        with patch.dict(PREVIOUS_ARCHIVES, {self.target: audit.digest(self.previous)}):
            record = audit.load(self.receipt)
            del record["upgrade"]
            self.receipt.write_text(json.dumps(record))
            with self.assertRaises(ValueError):
                verify(self.release, self.commit, self.version)
            banners = ["\n".join(metadata(self.target, version, commit, "impersonate")).encode()
                       for version, commit in [("0.23.0", audit.PREVIOUS), (self.version, self.commit)]]
            command.side_effect = banners + banners + banners[::-1]
            self.run_audit()
            self.assertEqual(len(verify(self.release, self.commit, self.version)), 5)
            history.side_effect = ValueError("failed rollback")
            with self.assertRaisesRegex(ValueError, "failed rollback"):
                self.run_audit()
            with self.assertRaises(ValueError):
                verify(self.release, self.commit, self.version)
            with self.assertRaisesRegex(ValueError, "executable identity"):
                self.run_audit()
            self.assertEqual(history.call_count, 2)

    def test_fallback_fails_on_draft_or_changed_stable_download(self):
        stable = b"old"
        digest = sha256(stable).hexdigest()
        for folder in ("public", "dist"):
            path = self.root / folder / "quality/v0.23.0.json"
            path.parent.mkdir(parents=True)
            path.write_bytes(stable)
        with patch.object(audit, "FALLBACK", digest), patch.object(
                audit, "load", return_value=dict(fallback=dict(tag="v0.23.0", schema_version=3, sha256=digest))):
            audit.verify_docs(self.root)
            for draft in ("integrate", "quality-preview-024", "quality/v0.24.0-preview.json"):
                marker = self.root / "dist" / draft
                marker.write_bytes(b"draft")
                with self.assertRaisesRegex(ValueError, "unapproved draft"):
                    audit.verify_docs(self.root)
                marker.unlink()
            path.write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "stable download"):
                audit.verify_docs(self.root)
