"""Regression tests for invariant accounting and the pinned historical receipt."""

import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from compare import git_bytes, load
from invariants import evaluate, read_manifest, rust_case
from snapshot import REPLAY_COMMIT, REPLAY_SHA256, REPLAY_TAG, SUITE, digest, replay_release


class LabTests(unittest.TestCase):
    def test_reviewed_receipt_matches_release_sources(self):
        history = Path(__file__).with_name("history")
        report_path = history / f"{REPLAY_TAG}.json"
        receipt = json.loads((history / "receipts" / report_path.name).read_text())
        report = load(report_path)
        self.assertEqual(digest(report_path), REPLAY_SHA256)
        self.assertEqual(receipt["report_sha256"], REPLAY_SHA256)
        for field in ("source_revision", "harness_revision"):
            self.assertEqual(receipt[field], REPLAY_COMMIT)
        self.assertEqual(receipt["input_sha256"], report["input_sha256"])
        self.assertEqual(receipt["case_ids"], sorted(row["id"] for row in report["cases"]))
        self.assertEqual(receipt["suite_sha256"], report["suite_sha256"])
        files = {f"bench/registry-quality/{name}": sha
                 for name, sha in receipt["harness_sha256"].items()}
        files["Cargo.lock"] = receipt["lockfile_sha256"]
        files[SUITE] = receipt["suite_sha256"]
        for path, expected in files.items():
            source = git_bytes("cat-file", "blob", f"{REPLAY_COMMIT}:{path}")
            self.assertEqual(hashlib.sha256(source).hexdigest(), expected)

    def test_replay_rejects_unpinned_revision_before_running_code(self):
        with self.assertRaisesRegex(ValueError, "unknown replay revision"):
            replay_release(Path.cwd(), REPLAY_TAG, "1" * 40)

    def test_missing_rust_test_is_not_a_success(self):
        with patch("invariants.subprocess.run", return_value=subprocess.CompletedProcess(
                [], 0, stdout="running 0 tests\ntest result: ok. 0 passed")):
            self.assertFalse(rust_case("adler-core", "missing"))

    def test_duplicate_invariant_rejected(self):
        data = read_manifest()
        data["cases"].append(data["cases"][0])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            path.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "duplicate case ID"):
                read_manifest(path)

    @patch("invariants.rust_case", return_value=True)
    def test_independent_cases_and_missing_or_changed_checks(self, rust):
        manifest = read_manifest()
        checks = {key: True for row in manifest["cases"] for key in row.get("checks", [])}
        result = evaluate(manifest, checks)
        self.assertEqual(result["total"], len(manifest["cases"]))
        self.assertEqual(result["failed"], 0)
        self.assertEqual(rust.call_count, 2)
        checks["deadline"] = False
        checks["resumed"] = False
        self.assertEqual(evaluate(manifest, checks)["failed"], 1)
        del checks["deadline"]
        with self.assertRaisesRegex(ValueError, "missing saved report"):
            evaluate(manifest, checks)

    def test_changed_metadata_expectation_fails(self):
        manifest = read_manifest()
        row = next(row for row in manifest["cases"] if row["id"] == "unknown-freshness")
        row["expected"]["freshness_unknown"] = 0
        result = evaluate({"suite": manifest["suite"], "cases": [row]}, {})
        self.assertEqual(result["failed"], 1)
