"""Mutate generated inputs only. No adapter, executable or predictions."""
import unittest

import parents22
import reviewer22
import variants22


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.data = parents22.load()
        self.primary = parents22.primary(self.data)
        self.variants = variants22.build(self.primary)

    def check(self):
        return reviewer22.check(self.data, self.primary, self.variants)

    def test_support(self):
        self.assertEqual(self.check(), dict(parents=40, primary=120, shared_shapes=7,
                                            saved=1080, accounting=120))

    def test_shared_name(self):
        left, right = (next(p for p in self.data["parents"] if p["split"] == split)
                       for split in ("development", "sealed"))
        old, new = right["directory"]["present"], left["directory"]["present"]
        right["directory"]["present"] = new
        right["observations"][new] = right["observations"].pop(old)
        with self.assertRaisesRegex(ValueError, "shared username"):
            self.check()

    def test_pending_card_relabelled(self):
        source = next(p for p in self.data["parents"] if p["withheld"])
        source["withheld"].clear()
        with self.assertRaisesRegex(ValueError, "withholding policy"):
            self.check()

    def test_rehashed_leaked_label(self):
        item = self.primary[0]
        item["fixture"]["label"] = item["reference"]
        item["fixture_sha256"] = reviewer22.digest(item["fixture"])
        with self.assertRaisesRegex(ValueError, "primary fixture binding"):
            self.check()

    def test_wrong_conflict_order(self):
        child = next(c for c in self.variants["saved"] if c["variant"] == "conflict")
        child["fixture"]["outcomes"].reverse()
        child["fixture_sha256"] = reviewer22.digest(child["fixture"])
        with self.assertRaisesRegex(ValueError, "saved row content"):
            self.check()

    def test_reason_separate_from_verdict(self):
        self.variants["saved"][0]["expected_reason"] = "deadline"
        with self.assertRaisesRegex(ValueError, "variant policy"):
            self.check()

    def test_missing_output_points_to_wrong_sibling(self):
        child, other = self.variants["accounting"][:2]
        child["fixture"] = other["fixture"]
        child["fixture_sha256"] = other["fixture_sha256"]
        with self.assertRaisesRegex(ValueError, "missing output binding"):
            self.check()

    def test_variant_coverage(self):
        self.variants["accounting"].pop()
        with self.assertRaisesRegex(ValueError, "variant coverage"):
            self.check()


if __name__ == "__main__":
    unittest.main()
