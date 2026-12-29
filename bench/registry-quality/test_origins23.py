"""Synthetic counterexamples for the local-history portion of the pilot."""
import unittest

import origins23 as origin


class OriginTests(unittest.TestCase):
    def setUp(self):
        self.original = {"name": "Fixture", "url": "https://fixture.invalid/"}
        self.initial = origin.revision(self.original, {})
        self.row = dict(rule_revision=self.initial, upstream=None)
        self.trace = dict(first_commit=origin.INITIAL, disposition="unresolved",
                          changed_template=False, upstream=None, license_note="retain",
                          rules=[(origin.INITIAL, self.initial)])

    def classify(self, imported=False):
        return origin.classify(self.trace, self.row, self.original, imported,
                               [dict(commit="abc", kind="comparison_only")], "notice")

    def test_mentions_and_banner_alone_leave_origin_unknown(self):
        actual = self.classify()
        self.assertEqual(actual["reason"], "bundle_only")
        self.assertEqual(actual["decision"], "defer")
        self.assertIsNone(actual["upstream"])
        self.assertNotIn("field_import", actual["evidence"])

    def test_field_citation_does_not_cover_the_whole_rule(self):
        self.trace["rules"].append((origin.FIELD_COMMIT, "new"))
        self.row["rule_revision"] = "new"
        actual = self.classify(True)
        self.assertEqual(actual["reason"], "field_only")
        self.assertEqual(actual["evidence"]["field_import"]["source"], "sherlock")
        self.assertIsNone(actual["upstream"])
        with self.assertRaisesRegex(ValueError, "stale"):
            self.classify(False)

    def test_review_rejects_stale_or_new_evidence(self):
        for change in (dict(changed_template=True), dict(upstream="other"),
                       dict(citation_sha256="new"), dict(disposition="confirmed"),
                       dict(first_commit="other"), dict(rules=[(origin.INITIAL, "other")])):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "stale"):
                origin.classify({**self.trace, **change}, self.row, self.original, False, [], "notice")
        self.row["rule_revision"] = "other"
        with self.assertRaisesRegex(ValueError, "stale"):
            self.classify()

    def test_batch_must_only_add_a_single_cited_field(self):
        before = {i: dict(name=str(i)) for i in range(81)}
        after = {k: dict(v, regex_check="fixture") for k, v in before.items()}
        message = "81 sites picked up their `regex_check` from upstream Sherlock"
        self.assertEqual(origin.field_import(before, after, message), set(before))
        with self.assertRaisesRegex(ValueError, "attribution"):
            origin.field_import(before, after, "unspecified import")
        after[0]["tags"] = ["new"]
        with self.assertRaisesRegex(ValueError, "delta"):
            origin.field_import(before, after, message)
        del after[0]
        with self.assertRaisesRegex(ValueError, "membership"):
            origin.field_import(before, after, message)
