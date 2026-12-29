"""Stage 09 registry publication checks using only files present in the archive."""
import json
import unittest
from unittest.mock import patch

import catalog09


class CatalogReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch("subprocess.check_output", side_effect=AssertionError("requires a checkout")):
            cls.sections = catalog09.sections()

    def test_membership_scopes_and_overlapping_gaps(self):
        registry = self.sections["registry"]
        rows = {name: item["value"] for name, item in registry["metrics"].items()}
        self.assertEqual(registry["denominator"], rows["overlaps"] + rows["disabled"] + rows["enabled"])
        self.assertEqual(rows["enabled"], rows["default"] + rows["restricted"])
        self.assertEqual((rows["missing_attribution"], rows["missing_tags"]), (360, 246))
        self.assertEqual((rows["default_missing_attribution"], rows["default_missing_tags"]), (304, 211))
        self.assertEqual(rows["blocked"], rows["plaintext"] + rows["unsupported"] - rows["both"])
        self.assertEqual(rows["default"], rows["eligible_ceiling"] + rows["blocked"])
        self.assertEqual((rows["blocked"], rows["eligible_ceiling"]), (645, 1560))

    def test_policy_review_is_not_dated_validation(self):
        validation = self.sections["validation"]
        rows = {name: item["value"] for name, item in validation["metrics"].items()}
        self.assertEqual(validation["denominator"], rows["current"] + rows["expired"] + rows["unknown"])
        self.assertEqual((rows["unknown"], rows["default_unknown"]), (2575, 2205))
        self.assertEqual((rows["distinct_revisions"], rows["reviewed_revisions"]), (2574, 652))
        self.assertEqual((rows["validated_revisions"], rows["conflicts"]), (0, 1))

    def changed(self, path, change):
        original = catalog09.read_json

        def read(filename):
            data = original(filename)
            if path == filename:
                change(data)
            return data

        with patch.object(catalog09, "read_json", side_effect=read):
            return catalog09.sections()

    def test_unreviewed_revision_and_inconsistent_receipts_fail(self):
        def revise(data):
            next(iter(data.values()))[0] = "0" * 64

        with self.assertRaisesRegex(ValueError, "policy or rule changed"):
            self.changed(catalog09.POLICY, revise)
        with self.assertRaisesRegex(ValueError, "review disagrees"):
            self.changed(catalog09.CENSUS, lambda d: d["cohorts"]["default"].update(missing_attribution=0))
        with self.assertRaisesRegex(ValueError, "unreviewed"):
            self.changed(catalog09.DIGESTS, lambda d: d.clear())

    def test_same_total_constraint_transfer_is_rejected(self):
        def transfer(census):
            counts = census["cohorts"]["default"]["constraints"]
            counts["none"] += 1
            counts["compiled"] -= 1

        with self.assertRaisesRegex(ValueError, "review disagrees"):
            self.changed(catalog09.CENSUS, transfer)

    def test_aggregate_publication_is_insensitive_to_private_extensions(self):
        result = self.changed(catalog09.CENSUS, lambda d: d.update(example="PrivateMarker"))
        self.assertEqual(self.sections, result)
        for section in result.values():
            self.assertTrue(all(type(metric["value"]) is int for metric in section["metrics"].values()))
            self.assertNotIn("PrivateMarker", json.dumps(section))
            self.assertTrue(all((catalog09.ROOT / source).is_file() for source in section["sources"]))
