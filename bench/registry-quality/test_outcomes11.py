"""Negative controls for the stage 11 paired public summary."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import outcomes11
import stage10
from merge_audit import read_json


class PublicOutcomeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sections = outcomes11.sections()

    def test_separate_populations(self):
        history = self.sections["regressions"]
        self.assertEqual((history["denominator"], history["suite"]), (18, "stage10-historical-v1"))
        historical = {k: row["value"] for k, row in history["metrics"].items()}
        self.assertEqual([historical[k] for k in ("votes", "vote_inputs", "vote_fp", "vote_fn",
                                                  "decoded", "saved", "sealed")], [12, 10, 1, 1, 30, 220, 90])
        primary = self.sections["outcomes"]
        self.assertEqual((primary["denominator"], primary["suite"]), (120, "stage10-synthetic-v1"))
        values = {k: row["value"] for k, row in primary["metrics"].items()}
        self.assertEqual([values[k] for k in ("parents", "present", "absent", "indeterminate",
                                              "saved", "empty", "missing")], [40, 40, 40, 40, 1080, 120, 120])
        self.assertEqual([values[k] for k in ("recall", "coverage", "decided_accuracy")], [75, 75, 100])
        self.assertEqual({k for k, v in values.items() if v is None}, {"accuracy_gain", "live_accuracy"})

    def test_no_rows_or_observation_keys(self):
        published = json.dumps(self.sections)
        rows = read_json(stage10.PAIRS)
        for key in ("id", "parent", "release_revision", "fixture", "username", "body", "final_url"):
            self.assertNotIn(f'"{key}":', published)
        self.assertFalse(any(row["id"] in published for row in rows["primary"]))

    def test_missing_is_distinct_from_zero(self):
        self.assertIsNone(outcomes11._percent("rate", dict(numerator=0, denominator=0))["value"])
        self.assertEqual(outcomes11._percent("rate", dict(numerator=0, denominator=20))["value"], 0)
        with self.assertRaises(ValueError):
            outcomes11._percent("rate", dict(numerator=1, denominator=3))

    def test_changed_and_missing_receipts(self):
        with TemporaryDirectory() as tmp:
            receipt = Path(tmp) / "fault.json"
            for name in ("TABLES", "PAIRS"):
                with self.subTest(name=name), patch.object(stage10, name, receipt):
                    with self.assertRaises(FileNotFoundError):
                        outcomes11.sections()
                    receipt.write_bytes(b"{}")
                    with self.assertRaisesRegex(ValueError, "receipts changed"):
                        outcomes11.sections()
                    receipt.unlink()

    def test_independent_reconstruction(self):
        replacement = read_json(stage10.TABLES)
        replacement["suites"]["primary"]["overall"]["candidate"]["fp"] = False
        with patch.object(stage10, "tables", return_value=replacement):
            with self.assertRaisesRegex(ValueError, "disagree"):
                outcomes11.sections()


if __name__ == "__main__":
    unittest.main()
