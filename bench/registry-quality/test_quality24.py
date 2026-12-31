import json
import unittest

import quality24 as q


class ClosedPreview(unittest.TestCase):
    def test_receipts_and_rendered_views(self):
        report = q.build()
        for file, output in q.outputs(report).items():
            self.assertEqual(file.read_bytes(), output.encode())
            self.assertNotRegex(output, r"(/Users/|/home/|@|private-guide|fixture.invalid)")
        self.assertEqual(len(report["archived_v023_control"]), 36)
        self.assertEqual(report["observations"], 0)
        self.assertTrue(all(value is None for value in report["accuracy"].values()))
        self.assertEqual(report["fallback"]["schema_version"], 3)
        self.assertEqual(json.loads(q.PREVIEW.read_bytes()), report)

    def test_block_before_json_and_markdown(self):
        for change in (dict(claims_allowed=True), dict(observations=1), dict(intake="open"),
                       dict(withdrawn=True), dict(suppressed=True), dict(direction="improved"),
                       dict(accuracy={"precision": 0.99}), dict(private_path="/Users/fixture"),
                       dict(candidate_latency=0), dict(status="release")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                q.outputs({**q.build(), **change})
