"""Public stage 11 outcomes must match the reviewed offline cut exactly."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import compare23
import gate23
import outcomes23
import panel23
from merge_audit import read_json
from snapshot import digest


class PublicResults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = outcomes23.build()

    def test_suites_never_contribute_panel_support(self):
        suites = self.report["synthetic"]
        self.assertEqual(suites["usage"], "regression_only")
        self.assertEqual(suites["independent_support"], 0)
        self.assertEqual(suites["historical"], dict(votes=12, groups=10, ambiguous=2, scored=8,
                                                    missed=1, required_abstentions=2, gains=0, losses=0))
        for name, total in (("decoded_response", 144), ("saved_projection", 220)):
            row = suites[name]
            self.assertEqual(row["cases"], total)
            self.assertEqual(row["stable_matches"], total)
            self.assertEqual(row["candidate_matches"], total)
            self.assertEqual(row["changed"] + row["missing"], 0)
            self.assertEqual(sum(row["expected"].values()), total)
        self.assertEqual(suites["saved_projection"]["variants"], 40)
        self.assertEqual(len(set(suites["executables"].values())), 4)

    def test_zero_representation_but_undefined_performance(self):
        panel = self.report["panel"]
        self.assertEqual((panel["eligible"], panel["counts"]["represented"]), (1560, 0))
        self.assertEqual(panel["representation"], 0)
        self.assertEqual(panel["status"], "insufficient_evidence")
        self.assertFalse(panel["claims_allowed"] or panel["gain_proven"])
        self.assertIsNone(panel["live_accuracy"])
        self.assertEqual(len(panel["by_stratum"]), 3)
        for table in panel["by_stratum"].values():
            self.assertEqual(table, dict(groups=0, failed=0, missing=0))
        for side in ("baseline", "candidate"):
            self.assertEqual(len(panel[side]["metrics"]), 5)
            for key, metric in panel[side]["metrics"].items():
                self.assertEqual(metric, dict(numerator=0, denominator=0, value=None))
                self.assertEqual(panel["paired"][key], dict(delta=None, lower=None, upper=None, reason="undefined"))

    def test_no_private_bindings_or_examples(self):
        encoded = json.dumps(self.report)
        for key in ("username", "body", "site", "source", "snapshot_sha256", "id", "revision",
                    "contributor", "reviewer", "parent", "final_url", "fixture", "present-04"):
            self.assertNotIn(f'"{key}"', encoded)
        self.assertNotIn("://", encoded)

    def test_recomputed_public_cut_must_equal_archive(self):
        original = read_json(compare23.REPORT)
        def mutations():
            yield dict(original, schema_version=True)
            yield dict(original, gain_proven=True)
            yield dict(original, username="private")
            hidden = deepcopy(original)
            del hidden["accounting"]["counts"]["excluded"]
            yield hidden
            masked = deepcopy(original)
            masked["analysis"]["overall"]["candidate"]["rates"]["recall"]["value"] = 0
            yield masked
        for n, value in enumerate(mutations()):
            with self.subTest(case=n), patch.object(compare23, "public_cut", return_value=value):
                with self.assertRaisesRegex(ValueError, "comparison.json"):
                    outcomes23.build()

    def test_repinning_modified_control_cannot_hide_a_change(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "result.json"
            result = read_json(gate23.RESULT)
            result["historical"]["gains"] = 1
            path.write_bytes(gate23.render(result))
            with patch.object(gate23, "RESULT", path):
                with self.assertRaisesRegex(ValueError, "unreviewed"):
                    outcomes23.build()
                with patch.object(outcomes23, "CONTROL_LOCK", digest(path)):
                    with self.assertRaisesRegex(ValueError, "stale"):
                        outcomes23.build()

    def test_stale_build_binding_rejected(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "registration.json"
            registration = read_json(panel23.PLAN)
            registration["builds"]["candidate_sha256"] = "f" * 64
            path.write_text(panel23.render(registration), encoding="utf-8")
            with patch.object(panel23, "PLAN", path):
                with self.assertRaisesRegex(ValueError, "stale"):
                    outcomes23.build()
