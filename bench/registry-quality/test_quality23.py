"""Test the reviewed bytes and the two version boundaries of the public preview."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import quality23 as q


class QualityPreviewTests(unittest.TestCase):
    def setUp(self):
        self.data = q.PREVIEW.read_bytes()
        self.report = json.loads(self.data)
        self.page = q.PAGE.read_bytes()

    def test_canonical_tables_and_commands(self):
        q.verify(self.report, self.data, self.page)
        self.assertEqual(self.page.decode().split("```sh\n")[1].split("\n```")[0].splitlines(),
                         list(q.COMMANDS))
        self.assertEqual(self.page.count(b"Unavailable (0/0)"), 10)
        self.assertEqual(self.report["fallback"]["tag"], "v0.22.0")

    def test_even_consistently_replaced_files_fail(self):
        for path, value in (
            (("tag",), "v0.22.0"), (("status",), "release"), (("schema_version",), 2),
            (("sections", "metadata", "applied"), True),
            (("sections", "panel", "gain_proven"), True),
            (("sections", "panel", "counts", "excluded"), 1),
            (("sections", "ledger", "username"), "fictional"),
            (("sections", "synthetic", "independent_support"), 144),
        ):
            changed = deepcopy(self.report)
            node = changed
            for field in path[:-1]:
                node = node[field]
            node[path[-1]] = value
            with self.subTest(path=path), self.assertRaises(ValueError):
                q.verify(changed, q.render(changed), q.markdown(changed))

    def test_stale_table(self):
        with self.assertRaisesRegex(ValueError, "Markdown"):
            q.verify(self.report, self.data, self.page.replace(b"1,560", b"1,561"))

    def test_language_and_schema_checks(self):
        with patch.object(q.subprocess, "check_output", return_value="not a coverage result"):
            with self.assertRaisesRegex(ValueError, "coverage example"):
                q.examples(self.report, Path("fictional"), 2)

    def test_missing_or_replaced_stable_fallback(self):
        with TemporaryDirectory() as tmp:
            docs = Path(tmp)
            draft = docs / "scripts/preview-023"
            draft.mkdir(parents=True)
            (draft / q.PREVIEW.name).write_bytes(self.data)
            (draft / q.PAGE.name).write_bytes(self.page)
            release = docs / "public/quality/v0.22.0.json"
            release.parent.mkdir(parents=True)
            release.write_bytes(self.data)
            with self.assertRaisesRegex(ValueError, "stable fallback"):
                q.check_docs(self.report, docs)
