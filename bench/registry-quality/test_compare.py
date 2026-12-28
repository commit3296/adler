"""Offline comparisons use synthetic outcomes and local source fingerprints."""

import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from compare import ROOT, compare, load, validate_provenance
from metadata import FILES, audit


VERSION = tomllib.loads((ROOT / "Cargo.toml").read_text())["workspace"]["package"]["version"]
INPUTS = {name: hashlib.sha256((ROOT / "adler-core/data" / name).read_bytes()).hexdigest()
          for name in FILES}
METADATA = audit()


def report(**counts):
    return {
        "version": f"v{VERSION} (working tree)",
        "release_commit": None,
        "input_sha256": INPUTS.copy(),
        "suite_sha256": "a" * 64,
        "metadata_script_sha256": "c" * 64,
        "metadata": copy.deepcopy(METADATA),
        "synthetic": dict({"tp": 3, "tn": 3, "fp": 1, "fn": 1,
                           "uncertain_positive": 2, "uncertain_negative": 2}, **counts),
        "cases": [
            {"id": f"{label}-{index:02}", "expected": expected, "observed": observed}
            for label, expected, error in (("present", "found", "not_found"),
                                           ("absent", "not_found", "found"))
            for index, observed in enumerate([expected] * 3 + [error, "uncertain", "uncertain"], 1)
        ],
    }


class ComparisonTests(unittest.TestCase):
    def test_candidate_is_only_valid_as_the_matching_working_tree(self):
        with tempfile.TemporaryDirectory() as temp, patch("compare.ROOT", Path(temp)):
            root = Path(temp)
            (root / "Cargo.toml").write_text('[workspace.package]\nversion = "0.19.0-rc.1"\n')
            data = root / "adler-core/data"
            data.mkdir(parents=True)
            for name in FILES:
                (data / name).write_bytes((ROOT / "adler-core/data" / name).read_bytes())
            candidate = dict(report(), version="v0.19.0-rc.1 (working tree)")
            validate_provenance(candidate)
            with self.assertRaisesRegex(ValueError, "disagrees with Cargo.toml"):
                validate_provenance(dict(candidate, version="v0.19.0-rc.2 (working tree)"))
            with self.assertRaisesRegex(ValueError, "expected a release tag"):
                validate_provenance(dict(candidate, version="v0.19.0-rc.1"))

    def test_changed_audit_has_no_metadata_delta(self):
        current = dict(report(), metadata_script_sha256="d" * 64)
        result = compare(report(), current)
        self.assertEqual(result["status"], "incomparable")
        self.assertNotIn("metadata_changes", result)

    def test_same_and_improved(self):
        result = compare(report(), report())
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["synthetic_changes"], {})
        improved = report(tp=4, fn=0)
        improved["cases"][3]["observed"] = "found"
        result = compare(report(), improved)
        self.assertEqual(result["status"], "review_required")
        self.assertEqual(result["synthetic_changes"]["fn"]["delta"], -1)
        self.assertEqual(result["class_sizes"], {"positive": 6, "negative": 6})

    def test_each_regression_blocks_independently(self):
        # Aggregate error and abstention totals can hide opposite class trends.
        for changes, key in [
            (dict(fp=2, tn=2, fn=0, tp=4), "fp"),
            (dict(fn=2, tp=2, fp=0, tn=4), "fn"),
            (dict(uncertain_positive=3, fn=0), "uncertain_positive"),
            (dict(uncertain_negative=3, fp=0), "uncertain_negative"),
        ]:
            with self.subTest(key=key):
                result = compare(report(), report(**changes))
                self.assertEqual(result["status"], "regression")
                self.assertEqual(result["regressions"], [key])

    def test_equal_total_different_class_sizes(self):
        result = compare(report(), report(fp=2, tp=2))
        self.assertEqual(result["status"], "incomparable")
        self.assertEqual(len(result["reasons"]), 2)
        self.assertNotIn("synthetic_changes", result)

    def test_metadata_is_informational(self):
        before, after = report(), report()
        before["metadata"] = {"totals": {"entries": 5, "removed": 2}, "flag": True}
        after["metadata"] = {"totals": {"entries": 4, "new": 3}, "flag": False,
                             "totals/entries": 4, "label": "ignored"}
        result = compare(before, after)
        self.assertEqual(result["status"], "ok")
        changes = result["metadata_changes"]
        self.assertEqual(set(changes), {"/totals/entries", "/totals/removed",
                                       "/totals/new", "/totals~1entries"})
        self.assertEqual(changes["/totals/entries"]["delta"], -1)
        self.assertIsNone(changes["/totals/new"]["before"])
        self.assertIsNone(changes["/totals/removed"]["delta"])

    def test_reject_invalid_reports(self):
        missing = report()
        del missing["synthetic"]["fp"]
        partial = report()
        del partial["metadata"]["files"][FILES[0]]["entries"]
        inconsistent = report()
        inconsistent["metadata"]["totals"]["disabled"] = 1
        invalid = [None, [], {}, missing, dict(report(), version=" "),
                   partial, inconsistent, dict(report(), metadata={}),
                   dict(report(), metadata_script_sha256=None),
                   dict(report(), suite_sha256="g" * 64), dict(report(), metadata=[]),
                   dict(report(), synthetic=None), report(fp=-1), report(fn=True), report(accuracy=100),
                   report(tp=1.0), report(uncertain_negative=None),
                   report(fn=0, tp=0, uncertain_positive=0)]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            for text in [json.dumps(obj) for obj in invalid] + [
                    "{", '{"x":1,"x":2}', json.dumps(dict(report(), extra=float("nan")))]:
                with self.subTest(text=text):
                    path.write_text(text, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        load(path)

    def test_changed_case_ids_survive_equal_counts(self):
        current = report()
        a, b = current["cases"][0], current["cases"][3]
        a["observed"], b["observed"] = b["observed"], a["observed"]
        current["cases"].reverse()
        result = compare(report(), current)
        self.assertEqual(result["status"], "review_required")
        self.assertEqual(result["synthetic_changes"], {})
        self.assertEqual(result["case_changes"], {
            "present-01": {"before": "found", "after": "not_found"},
            "present-04": {"before": "not_found", "after": "found"},
        })

    def test_bad_cases_and_category_partitions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            for key, value in [("expected", "not_found"), ("observed", "not_found"),
                               ("observed", "invalid"), ("observed", None),
                               ("id", "absent-02"), ("id", "unexpected")]:
                bad = report()
                bad["cases"][0][key] = value
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    path.write_text(json.dumps(bad))
                    load(path)
            missing = report(tp=2)
            missing["cases"].pop(0)
            path.write_text(json.dumps(missing))
            with self.assertRaisesRegex(ValueError, "present-01"):
                load(path)
            for key in ("source_other", "disabled_other", "known_present_other", "source_extra"):
                bad = report()
                counts = bad["metadata"]["files"][FILES[0]]
                counts[key] = counts.get(key, 0) + 1
                bad["metadata"]["totals"][key] = 1
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, "categories"):
                    path.write_text(json.dumps(bad))
                    load(path)

    def test_tagged_inputs_require_exact_commit_and_digests(self):
        history = Path(__file__).with_name("history")
        before, after = (load(history / f"v{tag}.json") for tag in ("0.16.0", "0.17.0"))
        delta = compare(before, after)
        self.assertEqual(delta["status"], "review_required")
        self.assertEqual(compare(before, after, after["input_sha256"])["status"], "ok")
        self.assertEqual(set(delta["changed_inputs"]), set(FILES))
        self.assertEqual(compare(after, report())["status"], "incomparable")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            for bad in [dict(after, release_commit="0" * 40), dict(after, release_commit=None),
                        dict(after, input_sha256={}), dict(report(), release_commit="1" * 40),
                        {k: v for k, v in after.items() if k != "release_commit"},
                        {k: v for k, v in after.items() if k != "input_sha256"},
                        {k: v for k, v in report().items() if k != "cases"}] + [
                        dict(after, input_sha256={**after["input_sha256"], name: "1" * 64})
                        for name in FILES]:
                with self.subTest(version=bad["version"]), self.assertRaises(ValueError):
                    path.write_text(json.dumps(bad))
                    load(path)

    def test_changed_inputs_need_review_even_when_counts_match(self):
        old, new = report(), report()
        old["input_sha256"][FILES[0]] = "1" * 64
        self.assertEqual(compare(old, new)["status"], "review_required")
        self.assertEqual(compare(old, new, INPUTS)["status"], "ok")
        with self.assertRaisesRegex(ValueError, "reviewed input"):
            compare(old, new, old["input_sha256"])

    def test_paired_counter_edits_fail_for_tagged_and_local_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            for obj in [report(), load(Path(__file__).with_name("history") / "v0.19.0.json")]:
                obj["metadata"]["files"][FILES[0]]["freshness_unknown"] -= 1
                obj["metadata"]["totals"]["freshness_unknown"] -= 1
                path.write_text(json.dumps(obj))
                with self.assertRaisesRegex(ValueError, "metadata disagrees"):
                    load(path)

    def test_cli_exit_codes_and_json(self):
        with tempfile.TemporaryDirectory() as directory:
            baseline = Path(directory) / "baseline.json"
            current = Path(directory) / "current.json"
            baseline.write_text(json.dumps(report()), encoding="utf-8")
            regression = report(tn=2, fp=2)
            regression["cases"][6]["observed"] = "found"
            swapped = report()
            swapped["cases"][0]["observed"] = "not_found"
            swapped["cases"][3]["observed"] = "found"
            for data, code, status in [
                (report(), 0, "ok"),
                (regression, 1, "regression"),
                (swapped, 1, "review_required"),
                (dict(report(), release_commit="0" * 40), 2, "invalid"),
                (dict(report(), input_sha256={}), 2, "invalid"),
                (None, 2, "invalid"),
                (dict(report(), suite_sha256="b" * 64), 3, "incomparable"),
                (dict(report(), metadata_script_sha256="d" * 64), 3, "incomparable"),
                (dict(report(), metadata={}), 2, "invalid"),
            ]:
                with self.subTest(status=status):
                    current.write_text(json.dumps(data), encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, Path(__file__).with_name("compare.py"), baseline, current],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, code, result.stderr)
                    self.assertEqual(json.loads(result.stdout)["status"], status)


if __name__ == "__main__":
    unittest.main()
