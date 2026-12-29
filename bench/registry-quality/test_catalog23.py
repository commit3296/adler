"""Stage 11 catalog denominators, private field exclusions and receipt binding."""
import copy
import unittest
from unittest.mock import patch

import catalog23 as catalog


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = catalog.build()
        cls.baseline, cls.origins, cls.topics, cls.pilot, cls.parity = map(catalog.read_json, catalog.RECEIPTS)

    def test_ledger_and_client_denominators(self):
        ledger, scope = self.data["ledger"], self.data["scope"]
        self.assertEqual(ledger["raw"], 2575)
        self.assertEqual(ledger["validation_unknown"], ledger["raw"])
        self.assertEqual((ledger["disabled"], ledger["restricted"], ledger["overlap"]), (65, 41, 264))
        self.assertEqual(ledger["combined"], scope["ranked"] + scope["unranked"])
        self.assertEqual(ledger["base"], scope["base_blocked"] + scope["base_ceiling"])
        self.assertEqual((scope["ranked"], scope["ranked_ceiling"]), (40, 39))
        self.assertEqual((scope["base_ranked"], scope["base_ranked_ceiling"]), (32, 31))
        self.assertEqual((scope["blocked_tag_filters"], scope["selection_checks"]), (8, 295))
        self.assertEqual(scope["custom_lineage"], "unknown")

    def test_review_credit_is_separate_from_runtime_attribution(self):
        metadata = self.data["metadata"]
        self.assertEqual((metadata["applied"], metadata["full_closures"]), (25, 0))
        for name, expected in (("raw", (335, 322, 666)), ("ceiling", (269, 257, 489))):
            row = metadata[name]
            self.assertEqual((row["unknown_after"], row["unresolved_origin"], row["open"]), expected)
            self.assertEqual(row["open"], row["unresolved_origin"] + row["without_non_source"] - row["dual"])
            self.assertGreater(row["without_topic"], row["without_non_source"])
        self.assertNotIn("open", metadata["default"])

    def test_public_values_only(self):
        def check(obj):
            for key, value in obj.items():
                self.assertRegex(key, r"^[a-z_]+$")
                if isinstance(value, dict):
                    check(value)
                elif key == "custom_lineage":
                    self.assertEqual(value, "unknown")
                else:
                    self.assertIs(type(value), int)
                    self.assertGreaterEqual(value, 0)
        check(self.data)

    def test_hidden_exclusion_and_reclassified_gap_fail(self):
        pilot = copy.deepcopy(self.pilot)
        pilot["after"]["ceiling"]["delta"]["after"] -= 1
        with self.assertRaisesRegex(ValueError, "open metadata"):
            catalog._metadata(self.data["ledger"], self.origins, self.topics, pilot)
        topics = copy.deepcopy(self.topics)
        topics["populations"]["remaining"]["rows"] += 1
        with self.assertRaisesRegex(ValueError, "population"):
            catalog._metadata(self.data["ledger"], self.origins, topics, self.pilot)

    def test_stale_overlay_and_schema_type_substitution_fail(self):
        for field, value in (("overlay_sha256", "0" * 64), ("schema_version", True)):
            with self.subTest(field=field), patch.object(catalog.pilot23, "report",
                                                         return_value=dict(self.pilot, **{field: value})):
                with self.assertRaisesRegex(ValueError, "unverified"):
                    catalog.build()

    def test_unverified_client_receipt_fails_before_aggregation(self):
        with patch.object(catalog, "digest", return_value="0" * 64):
            with self.assertRaisesRegex(ValueError, "unverified"):
                catalog.build()
