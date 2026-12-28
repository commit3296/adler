"""Regression tests for invariant accounting and the pinned historical receipt."""

import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from compare import git_bytes, load
from invariants import SUBSETS, evaluate, metadata_case, read_manifest, rust_case
from snapshot import RELEASES, SUITE, digest, replay_release


class LabTests(unittest.TestCase):
    def test_reviewed_receipt_matches_release_sources(self):
        for tag, (commit, sha) in RELEASES.items():
            with self.subTest(tag=tag):
                self.check_receipt(tag, commit, sha)

    def check_receipt(self, tag, commit, sha):
        history = Path(__file__).with_name("history")
        report_path = history / f"{tag}.json"
        receipt = json.loads((history / "receipts" / report_path.name).read_text())
        report = load(report_path)
        self.assertEqual(digest(report_path), sha)
        self.assertEqual(receipt["report_sha256"], sha)
        for field in ("source_revision", "harness_revision"):
            self.assertEqual(receipt[field], commit)
        self.assertEqual(receipt["input_sha256"], report["input_sha256"])
        self.assertEqual(receipt["case_ids"], sorted(row["id"] for row in report["cases"]))
        self.assertEqual(receipt["suite_sha256"], report["suite_sha256"])
        files = {f"bench/registry-quality/{name}": sha
                 for name, sha in receipt["harness_sha256"].items()}
        files["Cargo.lock"] = receipt["lockfile_sha256"]
        files[SUITE] = receipt["suite_sha256"]
        for path, expected in files.items():
            source = git_bytes("cat-file", "blob", f"{commit}:{path}")
            self.assertEqual(hashlib.sha256(source).hexdigest(), expected)

    def test_replay_rejects_unpinned_revision_before_running_code(self):
        with self.assertRaisesRegex(ValueError, "unknown replay revision"):
            replay_release(Path.cwd(), "v0.20.0", "1" * 40)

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
        checks = {key: dict.fromkeys(SUBSETS.get(key, row["consumers"]), True)
                  for row in manifest["cases"] for key in row.get("checks", [])}
        result = evaluate(manifest, checks)
        self.assertEqual(result["total"], len(manifest["cases"]))
        self.assertEqual(result["failed"], 0)
        self.assertEqual(rust.call_count, 2)
        checks["deadline"]["cli"] = False
        checks["resumed"]["cli"] = False
        self.assertEqual(evaluate(manifest, checks)["failed"], 1)
        del checks["resumed"]["mcp"]
        with self.assertRaisesRegex(ValueError, "consumer"):
            evaluate(manifest, checks)
        del checks["deadline"]
        with self.assertRaisesRegex(ValueError, "missing saved report"):
            evaluate(manifest, checks)

    def test_changed_metadata_expectation_fails(self):
        manifest = read_manifest()
        row = next(row for row in manifest["cases"] if row["id"] == "unknown-freshness")
        row["expected"]["freshness_unknown"] = 0
        with self.assertRaises(ValueError):
            evaluate(manifest, {})

    def test_wrong_rejection(self):
        self.assertFalse(metadata_case([None], {"error": "invalid_disabled"}))
        self.assertFalse(metadata_case([], {"error": "invalid_disabled"}))
        self.assertFalse(metadata_case([{"disabled": "false"}], {"error": "invalid_label"}))

    def test_mutations(self):
        for mutation in ("clone", "swap", "missing", "empty", "unknown"):
            data = read_manifest()
            rows = data["cases"]
            if mutation == "clone":
                rows.append(dict(rows[-1], id="renamed"))
            elif mutation == "swap":
                rows[-1]["expected"], rows[-2]["expected"] = rows[-2]["expected"], rows[-1]["expected"]
            elif mutation == "missing":
                rows.pop()
            elif mutation == "empty":
                rows.clear()
            else:
                rows[0]["checks"] = ["unknown"]
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                evaluate(data, {})

    @patch("invariants.subprocess.run")
    def test_truncated_probe(self, run):
        from invariants import main
        run.return_value = subprocess.CompletedProcess([], 0, stdout='{"consumer_checks":')
        with patch("sys.argv", ["invariants.py", "binary"]), self.assertRaises(json.JSONDecodeError):
            main()
