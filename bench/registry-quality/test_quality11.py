"""End-to-end download pins and publication boundaries."""
from copy import deepcopy
import json
from unittest.mock import patch
import unittest

import quality11 as q


class Quality11Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = q.build()
        cls.archive = q.PREVIEW.read_bytes()

    def test_receipts(self):
        q.verify(self.report, self.archive)
        self.assertEqual(q.render(self.report), self.archive)
        self.assertEqual(list(self.report["sections"]), list(q.SUITES))
        for part in (self.report, *self.report["sections"].values()):
            body = {k: v for k, v in part.items() if k != "receipt"}
            self.assertEqual(part, q.signed(body))

    def test_changed_population_null_or_receipt(self):
        for field in ("denominator", "sources", "suite", "receipt", "unit", "metrics"):
            report = deepcopy(self.report)
            section = report["sections"]["outcomes"]
            if field == "metrics":
                section[field]["live_accuracy"]["value"] = 0
            else:
                del section[field]
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "stale"):
                q.verify(report, self.archive)
            with self.assertRaisesRegex(ValueError, "unreviewed"):
                q.verify(report, q.render(report))

    def test_public_fields(self):
        data = json.loads(self.archive)
        for key in ("username", "case_id", "site_id", "url", "body", "headers", "token",
                    "history", "observations", "scan_id", "outcomes_raw", "credential"):
            self.assertNotIn(f'"{key}":', self.archive.decode())
        part = dict(data["sections"]["scope"])
        part.pop("receipt")
        part.pop("tag")
        part["sources"] = list(part["sources"])
        for changes in (dict(username="test"), dict(denominator=True), dict(sources=[]),
                        dict(sources=["../outside"]), dict(notes=[]), dict(suite="other")):
            with self.assertRaises(ValueError):
                q.section("scope", dict(part, **changes))

    def test_wrong_tool_version(self):
        with patch.object(q, "command", side_effect=["rustc 0.0.0", "v24.21.0", "11.19.0"]):
            with self.assertRaisesRegex(ValueError, "toolchain"):
                q.verify_tools()

    def test_release_needs_clean_exact_tag(self):
        target = "1" * 40
        with patch.object(q.tomllib, "loads", return_value={"workspace": {"package": {"version": "0.22.0"}}}):
            for tag, status in (("2" * 40, ""), (target, " M Cargo.toml")):
                with patch.object(q, "command", side_effect=[target, tag, status]):
                    with self.assertRaisesRegex(ValueError, "tagged"):
                        q.release(self.report)
            with patch.object(q, "command", side_effect=[target, target, ""]):
                actual = q.release(self.report)
                self.assertEqual((actual["revision"], actual["status"]), (target, "release"))
                self.assertEqual(self.report["status"], "preview")
                self.assertNotEqual(actual["receipt"], self.report["receipt"])
