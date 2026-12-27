"""Unit fixtures contain tokens only. No external calls or platform observations."""

import json
import unittest

from measure import PLATFORMS, plan, project_link, questions, report, template

BANK = questions()


def fixture(**fields):
    record = template(("gemini", "web", "q01", 1), BANK)
    record.update(model="TEST", captured_at="2000-01-01T00:00:00Z",
                  answer="control", recommended=False)
    record.update(fields)
    return json.dumps(record)


class SurveyTests(unittest.TestCase):
    def test_unobserved_sources(self):
        rows = [fixture(mode="auto", sources=None)]
        group = report(rows, BANK)["auto_groups"][0]
        self.assertEqual(group["answered"], 1)
        self.assertIsNone(group["citation_pct"])
        rows.append(fixture(mode="auto", repeat=2, sources=["https://adler-docs.pages.dev/"]))
        group = report(rows, BANK)["auto_groups"][0]
        self.assertEqual(group["sources_checked"], 1)
        self.assertEqual(group["citation_pct"], 100)

    def test_matrix(self):
        keys = list(plan(BANK, PLATFORMS))
        self.assertEqual(len(set(keys)), 720)
        self.assertEqual(len(set(BANK.values())), 30)
        rows = [json.dumps(template(key, BANK)) for key in keys]
        data = report(rows, BANK)
        self.assertEqual(data["planned"], 720)
        self.assertEqual(data["answered"], 0)
        self.assertEqual(len(data["groups"]), 8)
        for group in data["groups"]:
            self.assertEqual(group["missing"], 90)
            self.assertIsNone(group["mention_pct"])
        self.assertEqual(len(list(plan(BANK, PLATFORMS, ("auto",)))), 360)

    def test_auto_separate(self):
        data = report([fixture(mode="auto")], BANK)
        self.assertEqual(data["planned"], 720)
        self.assertEqual(data["answered"], 0)
        self.assertEqual(data["auto_answered"], 1)
        self.assertEqual(data["auto_groups"][0]["mention_pct"], 0)
        self.assertIsNone(data["auto_groups"][0]["accuracy_pct"])

    def test_independent_groups(self):
        rows = [
            fixture(answer="adler-cli", recommended=True, rank=3, accurate=True,
                    sources=["https://crates.io/crates/adler-cli"] * 2),
            fixture(repeat=2, answer="Адлер Maigret", peers=["maigret"]),
            fixture(repeat=3, answer="Adler32"),
            fixture(platform="claude", answer="Adler", recommended=True, rank=4,
                    accurate=False),
            fixture(mode="off"),
        ]
        groups = {(g["platform"], g["mode"]): g for g in report(rows, BANK)["groups"]}
        web = groups["gemini", "web"]
        self.assertEqual(web["answered"], 3)
        self.assertEqual(web["mention_pct"], 66.67)
        self.assertEqual(web["top3_pct"], 33.33)
        self.assertEqual(web["citation_pct"], 33.33)
        self.assertEqual(web["accuracy_pct"], 100)
        self.assertEqual(web["share_of_voice_pct"], 66.67)
        self.assertEqual(groups["claude", "web"]["recommendation_pct"], 100)
        self.assertEqual(groups["claude", "web"]["top3_pct"], 0)
        self.assertEqual(groups["claude", "web"]["accuracy_pct"], 0)
        self.assertEqual(groups["gemini", "off"]["mention_pct"], 0)

    def test_project_links(self):
        for url in ("https://github.com/commit3296/adler/releases",
                    "https://adler-docs.pages.dev/install/", "https://docs.rs/adler-mcp",
                    "https://docs.rs/crate/adler-core/0.17.0"):
            self.assertTrue(project_link(url))
        for url in ("https://github.com/commit3296/adler-fork",
                    "https://adler-docs.pages.dev.example.org",
                    "https://crates.io/crates/adler", "https://docs.rs/crate"):
            self.assertFalse(project_link(url))

    def test_reject_invalid_data(self):
        for change in ({"repeat": True}, {"rank": 1}, {"answer": ""},
                       {"question": "changed"}, {"prompt_id": "q31"},
                       {"recommended": True}, {"mode": "maybe"},
                       {"platform": "codex"}, {"model": None}, {"sources": ["relative"]},
                       {"captured_at": "2000-01-01"}, {"accurate": False},
                       {"peers": ["sherlock", "sherlock"]}, {"peers": ["unknown"]},
                       {"answer": "adler", "recommended": True, "rank": False}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "line 1"):
                report([fixture(**change)], BANK)
        with self.assertRaisesRegex(ValueError, "line 2: duplicate slot"):
            report([fixture(), fixture()], BANK)

    def test_separate_pilot(self):
        pilot = report([fixture(platform="codex")], BANK, ("codex",))
        self.assertEqual(pilot["study"], "pilot")
        self.assertEqual(pilot["planned"], 180)
        self.assertEqual(pilot["answered"], 1)


if __name__ == "__main__":
    unittest.main()
