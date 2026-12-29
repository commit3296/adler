"""Private lifecycle tests with disposable fictional bytes only."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

import consent23

OFFERED = "2027-02-10"
DELETE = "2027-04-01"
KEY = "a" * 64
PAYLOAD = b"fictional control"


def permission():
    return dict(role="partner", voluntary=True, offline_evaluation=True,
                independent_evidence=True, sanitized=True, sanitization="unchanged",
                site="base-94a3797815566325993811da", contributor="c" * 64,
                revision="2c4c0921bfcf4c663f55fa366c55ae57d5676d0e4e669f9b6a01085ed2232153",
                snapshot_sha256=sha256(PAYLOAD).hexdigest(), evidence_sha256="d" * 64,
                authorization_sha256="e" * 64, withdrawal_sha256="f" * 64,
                consent_date="2027-01-01", snapshot_date=OFFERED, evidence_date=OFFERED,
                delete_on=DELETE)


class ConsentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.vault = consent23.Vault(self.root)

    def admit(self):
        self.assertIsNone(self.vault.offer(KEY, permission(), PAYLOAD, OFFERED))

    def test_active_binding_and_rejection_of_stale_records(self):
        self.admit()
        rows = self.vault.records(OFFERED)
        self.assertEqual(consent23.active(rows, OFFERED),
                         {KEY: {k: permission()[k] for k in consent23.BINDING}})
        self.assertEqual(self.vault.read(KEY, OFFERED), PAYLOAD)
        for bad in (rows + rows, [dict(rows[0], handle="private")]):
            with self.assertRaises(ValueError):
                consent23.active(bad, OFFERED)
        for day in ("2027-02-09", DELETE):
            with self.assertRaises(ValueError):
                consent23.active(rows, day)
        (self.vault.snapshots / KEY).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "digest"):
            self.vault.records(OFFERED)

    def test_reject_before_persisting_unapproved_material(self):
        invalid = [
            (dict(role="unknown"), "permission"), (dict(voluntary=1), "permission"),
            (dict(offline_evaluation=False), "permission"), (dict(withdrawal_sha256=""), "permission"),
            (dict(independent_evidence=False), "evidence"), (dict(evidence_sha256=""), "evidence"),
            (dict(sanitization="affected"), "altered"), (dict(sanitization="unknown"), "sanitization"),
            (dict(sanitized=False), "sanitization"), (dict(snapshot_date="2027-02-11"), "timing"),
            (dict(snapshot_date="2026-12-31", evidence_date="2026-12-31"), "timing"),
            (dict(evidence_date="2027-02-09"), "timing"), (dict(delete_on=OFFERED), "retention"),
            (dict(snapshot_sha256="1" * 64), "binding"), (dict(authorization_sha256=""), "permission"),
            (dict(site="invalid"), "binding"), (dict(raw="sensitive"), "permission"),
            (dict(site="wmn-" + "9" * 24), "binding"), (dict(revision="0" * 64), "binding"),
        ]
        for i, (changes, reason) in enumerate(invalid):
            with self.subTest(i=i):
                key = f"{i:064x}"
                self.assertEqual(self.vault.offer(key, dict(permission(), **changes), PAYLOAD, OFFERED), reason)
        self.assertEqual(list(self.vault.snapshots.iterdir()), [])
        rows = self.vault.records(OFFERED)
        self.assertTrue(all(set(r) == {"id", "offered_on", "state", "reason"} for r in rows))
        self.assertEqual(consent23.summary(rows, OFFERED)["excluded"], len(invalid))

    def test_withdrawal_drops_review_and_snapshot_and_blocks_reuse(self):
        self.admit()
        (self.vault.reviews / KEY).write_bytes(b"review")
        for _ in range(2):
            self.vault.withdraw(KEY, OFFERED)
        self.assertFalse((self.vault.reviews / KEY).exists())
        self.assertFalse((self.vault.snapshots / KEY).exists())
        rows = self.vault.records(OFFERED)
        self.assertNotIn("permission", rows[0])
        self.assertEqual(consent23.active(rows, OFFERED), {})
        self.assertEqual(consent23.summary(rows, OFFERED),
                         dict(offered=1, accepted=1, withdrawn=1, expired=0, excluded=0,
                              active=0, reasons={"withdrawn": 1}))
        with self.assertRaises(ValueError):
            self.vault.read(KEY, OFFERED)
        with self.assertRaises(ValueError):
            self.admit()

    def test_expiry_at_boundary_is_irreversible(self):
        self.admit()
        self.vault.offer("0" * 64, permission(), PAYLOAD, OFFERED)
        with self.assertRaisesRegex(ValueError, "expired"):
            self.vault.read(KEY, DELETE)
        self.assertFalse((self.vault.snapshots / KEY).exists())
        self.assertEqual(consent23.summary(self.vault.records(DELETE), DELETE)["expired"], 2)
        self.assertEqual(list(self.vault.snapshots.iterdir()), [])
        with self.assertRaises(ValueError):
            self.vault.read(KEY, OFFERED)

    def test_interrupted_purge_is_retried_without_restoring_access(self):
        self.admit()
        path = self.vault.reviews / KEY
        path.mkdir()
        with self.assertRaises(OSError):
            self.vault.withdraw(KEY, OFFERED)
        with self.assertRaises(ValueError):
            self.vault.read(KEY, OFFERED)
        path.rmdir()
        path.write_bytes(b"pending deletion")
        self.assertEqual(self.vault.records(OFFERED)[0]["state"], "withdrawn")
        self.assertFalse(path.exists())

    def test_reject_unsafe_storage_and_keys(self):
        for key in ("../path", "", None):
            with self.assertRaises(ValueError):
                self.vault.offer(key, permission(), PAYLOAD, OFFERED)
        self.admit()
        target = self.root / "other"
        target.write_bytes(PAYLOAD)
        path = self.vault.snapshots / KEY
        path.unlink()
        path.symlink_to(target)
        with self.assertRaises(ValueError):
            self.vault.read(KEY, OFFERED)
        self.vault.withdraw(KEY, OFFERED)
        self.assertEqual(target.read_bytes(), PAYLOAD)
        self.root.chmod(0o755)
        with self.assertRaises(ValueError):
            consent23.Vault(self.root)
        self.root.chmod(0o700)
        (self.root / ".git").mkdir()
        with self.assertRaises(ValueError):
            consent23.Vault(self.root)

    def test_unknown_state_cannot_trigger_deletion(self):
        self.admit()
        path = self.vault.ledger / KEY
        path.write_text(json.dumps(dict(json.loads(path.read_bytes()), state="invalid")))
        with self.assertRaises(ValueError):
            self.vault.expire(OFFERED)
        self.assertEqual((self.vault.snapshots / KEY).read_bytes(), PAYLOAD)

    def test_redirected_folder_cannot_delete_unrelated_files(self):
        self.admit()
        other = self.root / "other"
        other.mkdir(mode=0o700)
        target = other / KEY
        target.write_bytes(b"keep")
        self.vault.reviews.rmdir()
        self.vault.reviews.symlink_to(other)
        with self.assertRaises(ValueError):
            self.vault.withdraw(KEY, OFFERED)
        self.assertEqual(target.read_bytes(), b"keep")

    def test_public_counts_do_not_reveal_case_fields(self):
        self.admit()
        counts = consent23.summary(self.vault.records(OFFERED), OFFERED)
        self.assertEqual(counts["active"], 1)
        for secret in (KEY, *[permission()[k] for k in consent23.BINDING]):
            self.assertNotIn(secret, json.dumps(counts))
