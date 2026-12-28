"""Check published measurements without rerunning timing-sensitive workloads."""

from pathlib import Path
import unittest

import report


HERE = Path(__file__).resolve().parent
ARCHIVE = HERE / "v0.19.0-macos-arm64.json"


class PublishedReportTests(unittest.TestCase):
    def test_documented_table_matches_samples(self):
        data = report.load(ARCHIVE)
        self.assertEqual(data["profile"], "release")
        self.assertEqual((data["samples"], data["warmup"]), (41, 3))
        self.assertEqual(data["machine"]["arch"], "arm64")
        self.assertIn("adler 0.18.0\n", data["binaries"]["baseline"]["version"])
        self.assertIn("31337c55fdd0", data["binaries"]["candidate"]["version"])
        self.assertNotEqual(data["binaries"]["baseline"]["sha256"],
                            data["binaries"]["candidate"]["sha256"])
        self.assertIn(report.table(data), (HERE / "README.md").read_text(encoding="utf-8"))

    def test_dependency_comparison_matches_builds_and_samples(self):
        data = report.load(HERE / "v0.19.0-dependencies-macos-arm64.json")
        review = (HERE.parents[1] / "docs" / "v0.19.0-dependencies.md").read_text(encoding="utf-8")
        self.assertEqual(data["profile"], "release")
        self.assertEqual((data["samples"], data["warmup"]), (41, 3))
        self.assertEqual(data["machine"]["arch"], "arm64")
        for build, revision in (("baseline", "932f6d2d1446"), ("candidate", "36eedf15edc4")):
            self.assertIn(revision, data["binaries"][build]["version"])
            self.assertIn(revision, review)
        self.assertNotEqual(data["binaries"]["baseline"]["sha256"],
                            data["binaries"]["candidate"]["sha256"])
        self.assertIn(report.table(data), review)

    def test_missing_or_corrupt_samples_are_rejected(self):
        for defect in ("summary", "incomplete", "method", "fixture", "negative", "missing"):
            data = report.load(ARCHIVE)
            workload = data["workloads"]["history"]
            run = workload["candidate"]
            if defect == "summary":
                run["summary"]["cpu_ms"]["median"] = 0
            elif defect == "incomplete":
                run["samples"].pop()
            elif defect == "method":
                data["method"]["p95"] = "mean"
            elif defect == "fixture":
                workload["fixture_sha256"] = "0" * 64
            elif defect == "negative":
                run["samples"][0]["cpu_ms"] = -1
            else:
                del data["workloads"]["idle"]
            with self.subTest(defect=defect), self.assertRaises(ValueError):
                report.table(data)
