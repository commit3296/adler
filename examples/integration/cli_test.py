"""Run directly with ADLER_BIN pointing at the CLI under test."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import cli


HERE = Path(__file__).resolve().parent


class ReaderTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, HOME=temp.name, XDG_CACHE_HOME=temp.name)
        env.start()
        self.addCleanup(env.stop)

    def test_base_and_filtered_preview(self):
        base = cli.preview()
        self.assertEqual(base["state"], "partial")
        self.assertEqual(cli.preview(0)["state"], "rank_empty")
        self.assertEqual(cli.preview(50)["listed"], 32)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_five_states_and_additive_fields(self):
        for args, state in [
            (["--only", "missingmarker07"], "empty"),
            (["--top", "0"], "rank_empty"),
            (["--tag", "maps"], "all_blocked"),
            (["--top", "5"], "unblocked"),
            ([], "partial"),
        ]:
            with self.subTest(state=state):
                out = subprocess.check_output([os.environ.get("ADLER_BIN", "adler"),
                                               "--no-wmn", "--coverage", "--format", "json", *args])
                row = json.loads(out)
                row["future"] = "allowed"
                top = int(args[1]) if "--top" in args else None
                self.assertEqual(cli.read_preview(json.dumps(row), top)["state"], state)

    def test_invalid_previews(self):
        base = cli.preview()
        for key, value in [("listed", -1), ("catalog", "combined"), ("schema_version", 3),
                           ("top", 0), ("state", "empty"), ("ranked", 0), ("overlap", False)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                cli.read_preview(json.dumps({**base, key: value}))
        del base["state"]
        with self.assertRaises(KeyError):
            cli.read_preview(json.dumps(base))

    def test_incomplete_private_report(self):
        source = HERE / "incomplete-scan.json"
        (self.root / source.name).write_bytes(source.read_bytes())
        raw = subprocess.check_output([os.environ.get("ADLER_BIN", "adler"),
                                       "--scans-dir", self.root, "--report-scan", source.stem,
                                       "--report-format", "json"])
        result = cli.read_report(raw)
        self.assertEqual(result, cli.read_report((HERE / "incomplete.json").read_bytes()))
        self.assertEqual(result, dict(status="incomplete", negative_rows=1, unresolved_sites=1,
                                      unreturned_sites=1, cancelled_sites=0))

    def test_invalid_or_missing_execution(self):
        report = json.loads((HERE / "incomplete.json").read_bytes())
        for edit in [{"status": "finished"}, {"status": "other"}, {"selected": 0}, {"completed": True}]:
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                cli.read_report(json.dumps({**report, "execution": {**report["execution"], **edit}}))
        del report["execution"]
        with self.assertRaises(KeyError):
            cli.read_report(json.dumps(report))

    def test_truncation_is_an_error(self):
        for reader in [cli.read_preview, cli.read_report]:
            with self.assertRaises(ValueError):
                reader(b'{"schema_version":')
        frame = b'{"site":"Fixture","kind":"uncertain"}\n'
        self.assertEqual(list(cli.scan_rows([frame])), [json.loads(frame)])
        for tail in [frame[:-1], frame[:-3] + b"\n", b'{"type":"summary"}\n']:
            with self.assertRaises(ValueError):
                list(cli.scan_rows([frame, tail]))


if __name__ == "__main__":
    unittest.main()
