"""Local registry identity and provenance contract. Synthetic inputs only."""

from copy import deepcopy
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from metadata import FILES
from provenance import assemble, build, digest, encode_ledger, revision, row_id

BASE, EXTRA = FILES
AS_OF = date(2026, 12, 28)


def row(name, path, **fields):
    return {"name": name, "url": "https://example.invalid/" + path, **fields}


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.notes = Path(tmp.name)
        self.inputs = {
            BASE: {"sites": [
                row("Alpha", "a", tags=["source:maigret"]),
                row("Beta", "b", disabled=True, disabled_reason="duplicate of Alpha"),
            ]},
            EXTRA: {"sites": [
                row("BETA", "other", tags=["source:wmn"]),
                row("Gamma", "a", tags=["source:wmn"]),
            ]},
        }
        self.legacy = deepcopy(self.inputs)
        self.reviews = {"schema_version": 1, "aliases": {BASE: {}, EXTRA: {}},
                        "maintenance": {}, "validation": {}}
        self.key = row_id(BASE, "Alpha")

    def run_build(self):
        return build(self.inputs, self.reviews, AS_OF, self.notes, legacy=self.legacy)

    def claim(self):
        note = b"Synthetic review note"
        reference = digest(note)
        (self.notes / (reference + ".md")).write_bytes(note)
        return {"date": "2026-12-01", "expires": "2026-12-31", "evidence_sha256": reference,
                "rule_revision": revision(self.inputs[BASE]["sites"][0], {})}

    def test_shadowed_disabled_name_and_canonical_target_are_distinct(self):
        output, report = self.run_build()
        a, b = output[BASE]
        other_b, c = output[EXTRA]
        self.assertNotEqual(b["id"], other_b["id"])
        self.assertEqual(other_b["winner_ids"], [b["id"]])
        self.assertEqual(other_b["disposition"], "overlap_name_only")
        self.assertEqual(c["winner_ids"], [a["id"]])
        self.assertEqual(c["disposition"], "overlap_url_only")
        self.assertEqual(b["canonical_id"], a["id"])
        self.assertEqual(b["disposition"], "disabled")
        self.assertEqual(report["enabled_lost_to_disabled_name"], 1)
        self.assertEqual(report["freshness"]["unknown"], 4)

    def test_same_count_rename_requires_alias_and_keeps_rule(self):
        before = self.run_build()[0][BASE][0]
        self.inputs[BASE]["sites"][0]["name"] = "New"
        self.inputs[BASE]["sites"][1]["disabled_reason"] = "duplicate of New"
        with self.assertRaisesRegex(ValueError, "lost or reassigned"):
            self.run_build()
        self.reviews["aliases"][BASE] = {"New": ["Alpha"]}
        after = self.run_build()[0][BASE][0]
        self.assertEqual(before["id"], after["id"])
        self.assertEqual(before["rule_revision"], after["rule_revision"])
        self.reviews["aliases"][BASE]["New"].append("BETA")
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.run_build()

    def test_rule_revision_tracks_engine_and_not_attribution(self):
        self.inputs[BASE]["engines"] = {"E": {"signals": []}}
        rule = self.inputs[BASE]["sites"][0]
        rule["engine"] = "E"
        before = self.run_build()[0][BASE][0]
        rule.update(tags=["source:sherlock"], source="External")
        after = self.run_build()[0][BASE][0]
        self.assertEqual(before["rule_revision"], after["rule_revision"])
        self.assertNotEqual(encode_ledger(BASE, [before]), encode_ledger(BASE, [after]))
        self.assertEqual(after["upstream"], "sherlock")
        self.assertEqual(after["mirror_of"], "External")
        self.inputs[BASE]["engines"]["E"]["regex_check"] = "synthetic"
        self.assertNotEqual(after["rule_revision"], self.run_build()[0][BASE][0]["rule_revision"])

    def test_conflicting_attribution_and_lost_restrictions_fail(self):
        self.inputs[BASE]["sites"][0]["tags"].append("source:sherlock")
        with self.assertRaisesRegex(ValueError, "conflicting upstream"):
            self.run_build()
        self.inputs[BASE]["sites"][0]["tags"].pop()
        self.inputs[EXTRA]["sites"][1]["tags"].append("nsfw")
        with self.assertRaisesRegex(ValueError, "restriction"):
            self.run_build()

    def test_claims_need_matching_evidence_and_current_revision(self):
        claim = self.claim()
        for changes in ({"date": "2026-02-29"}, {"date": "2026-1-2"},
                        {"date": "2026-12-29"}, {"expires": "2026-11-01"},
                        {"evidence_sha256": "a" * 64}, {"rule_revision": "old"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.reviews["validation"][self.key] = dict(claim, **changes)
                self.run_build()
        del claim["evidence_sha256"]
        self.reviews["validation"][self.key] = claim
        with self.assertRaisesRegex(ValueError, "missing evidence"):
            self.run_build()

    def test_maintenance_is_not_validation_and_expiry_is_explicit(self):
        claim = self.claim()
        self.reviews["maintenance"][self.key] = {k: claim[k] for k in ("date", "evidence_sha256")}
        self.assertEqual(self.run_build()[1]["freshness"]["unknown"], 4)
        self.reviews["validation"][self.key] = claim
        self.assertEqual(self.run_build()[1]["freshness"]["current"], 1)
        claim["expires"] = AS_OF.isoformat()
        self.assertEqual(self.run_build()[1]["freshness"], {"unknown": 3, "expired": 1, "current": 0})
        (self.notes / (claim["evidence_sha256"] + ".md")).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "mismatched"):
            self.run_build()

    def test_bundles_are_repeatable_and_ledger_order_wins(self):
        ledgers, _ = self.run_build()
        for filename, source in self.inputs.items():
            entries = ledgers[filename]
            first = assemble(source, entries)
            self.assertEqual(json.loads(first), source)
            shuffled = deepcopy(source)
            shuffled["sites"].reverse()
            self.assertEqual(assemble(shuffled, entries), first)
            self.assertEqual(encode_ledger(filename, entries),
                             encode_ledger(filename, self.run_build()[0][filename]))
            with self.assertRaisesRegex(ValueError, "disagree"):
                assemble(source, [entries[0], entries[0]])


if __name__ == "__main__":
    unittest.main()
