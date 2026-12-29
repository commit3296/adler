"""Exercise approval and consumption only on temporary copies."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import freeze22
import holdout22 as gate


class FreezeTests(unittest.TestCase):
    def test_independence(self):
        freeze, _ = freeze22.build()
        for key in ("shared", "shared_with_stage06"):
            self.assertEqual(freeze["grouping"][key], dict(
                parents=0, payloads=0, shapes=7, signals=0, templates=0, usernames=0))

    def test_moved_siblings(self):
        _, batches = freeze22.build()
        primary = batches.pop("primary")
        left, right = (next(r for r in batches["saved"] if r["split"] == split)
                       for split in ("development", "sealed"))
        left["split"], right["split"] = right["split"], left["split"]
        with self.assertRaisesRegex(ValueError, "detached"):
            freeze22.grouping(freeze22.parents22.load(), primary, batches)


class GateTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("freeze.json", "review.json", "disagreements.json"):
            (self.root / name).write_bytes((gate.EVIDENCE / name).read_bytes())
        self.freeze = json.loads((self.root / "freeze.json").read_bytes())
        self.review = self.root / "review.json"
        self.ledger = self.root / "disagreements.json"
        self.first = self.root / "first-use.json"

    def approve(self, lock=gate.REVIEW_LOCK):
        return gate.approval(self.root, self.freeze, lock)

    def test_consumption(self):
        with patch.object(gate, "EVIDENCE", self.root), patch.object(
                gate, "build", return_value=(self.freeze, {"dummy": []})):
            self.assertIsNone(gate.check()["first_used_at"])
            self.assertFalse(self.first.exists())
            self.assertEqual(gate.begin_first_use(), {"dummy": []})
            receipt = self.first.read_bytes()
            self.assertEqual(gate.check()["status"], "regression_only")
            with self.assertRaises(FileExistsError):
                gate.begin_first_use()
            self.assertEqual(self.first.read_bytes(), receipt)

    def test_invalid_first_use(self):
        binding = self.approve()
        for raw in ("", "{}", json.dumps(dict(binding, first_used_at="2000-01-01T00:00:00Z")),
                    json.dumps(dict(binding, first_used_at=binding["reviewed_at"], review_sha256=""))):
            self.first.write_text(raw, encoding="utf-8")
            with self.assertRaises(ValueError):
                gate.usage(self.root, binding)
            with self.assertRaises(FileExistsError):
                gate.record_use(self.root, binding)

    def test_drift(self):
        self.freeze["batches"]["primary"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "freeze"):
            self.approve()

    def test_changed_approval_bytes(self):
        self.review.write_bytes(self.review.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            self.approve()

    def test_bad_review_even_if_repinned(self):
        valid = json.loads(self.review.read_bytes())
        for key, value in (("reviewer", self.freeze["prepared_by"]), ("decision", "pending"),
                           ("reviewed_at", "2099-01-01T00:00:00Z"), ("reviewed_at", "today"),
                           ("freeze_sha256", ""), ("scope", " ")):
            raw = json.dumps(dict(valid, **{key: value})).encode()
            self.review.write_bytes(raw)
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.approve(sha256(raw).hexdigest())

    def test_ledger(self):
        self.ledger.write_bytes(self.ledger.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "approval"):
            self.approve()
        self.ledger.write_bytes(b'[{"topic":"test","status":"pending","resolution":"tbd"}]')
        with self.assertRaisesRegex(ValueError, "unresolved"):
            self.approve()
