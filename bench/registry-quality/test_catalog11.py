"""Check review accounting, distinct blocks and aggregate-only publication."""
import json
import unittest
from unittest.mock import patch

import catalog11
from merge_audit import read_json


class PublicCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sections = catalog11.sections()

    def values(self, name):
        return {key: row["value"] for key, row in self.sections[name]["metrics"].items()}

    def test_distinct_scope(self):
        scope = self.values("scope")
        registry = self.values("registry")
        for prefix, listed, blocked, ceiling in (("default_", 2205, 645, 1560),
                                                  ("base_default_", 1821, 636, 1185)):
            self.assertEqual(scope[prefix + "listed"], listed)
            self.assertEqual(scope[prefix + "both"], 1)
            self.assertEqual(scope[prefix + "plaintext"] + scope[prefix + "unsupported"] - 1, blocked)
            self.assertEqual(scope[prefix + "blocked"], blocked)
            self.assertEqual(scope[prefix + "eligible"], ceiling)
            self.assertEqual(scope[prefix + "unknown"], listed)
        self.assertEqual(scope["default_eligible"], registry["eligible_ceiling"])
        self.assertEqual(scope["default_blocked"], registry["blocked"])

    def test_dated_validation(self):
        counts = self.values("validation")
        self.assertEqual([counts[k] for k in ("current", "expired", "unknown")], [0, 0, 2575])
        self.assertEqual(counts["unknown"], self.sections["validation"]["denominator"])
        self.assertEqual(counts["distinct_revisions"], 2574)
        self.assertIn("2026-12-29", self.sections["validation"]["notes"][0])

    def test_open_rows_do_not_double_count(self):
        backlog = self.values("backlog")
        total = self.sections["backlog"]["denominator"]
        self.assertEqual(total, backlog["missing_source"] + backlog["missing_non_source_tag"] - backlog["both"])
        self.assertEqual((total, backlog["open"]), (670, 666))
        self.assertEqual(backlog["confirmed_imports"], 13)
        self.assertEqual(backlog["unresolved_source"], 347)
        self.assertEqual(backlog["unresolved_tags"], 556)

    def test_stale_or_inconsistent_worklist(self):
        path = catalog11.batches22.RECEIPT
        batch = read_json(path)
        for change in (dict(as_of="2026-12-28"), dict(review=dict(batch["review"], both=245)),
                       dict(filters=dict(batch["filters"], selection_sha256="0" * 64))):
            with patch.object(catalog11, "read_json",
                              side_effect=lambda p: dict(batch, **change) if p == path else read_json(p)):
                with self.assertRaises(ValueError):
                    catalog11.sections()

    def test_missing_or_stale_scope_receipt(self):
        with patch.object(catalog11, "PARITY", catalog11.PARITY.with_name("missing.json")):
            with self.assertRaises(FileNotFoundError):
                catalog11.sections()
        with patch.object(catalog11, "PARITY", catalog11.batches22.RECEIPT):
            with self.assertRaisesRegex(ValueError, "scope comparison"):
                catalog11.sections()

    def test_no_registry_identities(self):
        public = json.dumps(self.sections)
        entries, _ = catalog11.review21.inputs()
        self.assertFalse(any(key in public or row["rule_revision"] in public for key, row in entries.items()))
        self.assertNotIn("https://", public)


if __name__ == "__main__":
    unittest.main()
