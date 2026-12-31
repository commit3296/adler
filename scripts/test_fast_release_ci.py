"""Offline coverage and failure checks for the read-only CI trial."""
import json
import os
import subprocess
import sys
import textwrap
import unittest

import fast_release_ci as ci


class TrialTests(unittest.TestCase):
    def test_frozen_commands_have_one_owner(self):
        workflow = ci.TRIAL.read_text()
        self.assertEqual(ci.render(ci.SOURCE.read_text()), workflow)
        self.assertEqual(workflow.count("persist-credentials: false"), 5)
        self.assertEqual(workflow.count("github.head_ref == 'fast-release/stages-1-5'"), 6)
        self.assertEqual(workflow.count("github.event.pull_request.head.repo.full_name == github.repository"), 6)
        self.assertEqual(workflow.count("name: Check trial revision and source parity"), 5)
        self.assertEqual(workflow.count("runs-on: ubuntu-latest"), 6)
        self.assertEqual(workflow.count("name: Build adler-web frontend"), 4)
        self.assertNotIn("pull_request_target", workflow)
        self.assertNotIn("contents: write", workflow)
        self.assertNotIn("continue-on-error", workflow)

    def test_drift_missing_or_duplicate_check_is_rejected(self):
        source = ci.SOURCE.read_text()
        with self.assertRaisesRegex(ValueError, "ci.yml changed"):
            ci.render(source.replace("cargo test --locked", "true"))
        for checks in (ci.LANES["rust"][1:], (*ci.LANES["rust"], 7)):
            with self.assertRaisesRegex(ValueError, "exactly one owner"):
                ci.render(source, {**ci.LANES, "rust": checks})

    def test_prerequisites_stay_with_consumers(self):
        lanes = ci.LANES
        self.assertLess(lanes["integration"].index(7), lanes["integration"].index(40))
        self.assertLess(lanes["integration"].index(12), lanes["integration"].index(24))
        self.assertLess(lanes["integration"].index(27), lanes["integration"].index(36))
        self.assertLess(lanes["registry"].index(23), lanes["registry"].index(28))
        self.assertLess(lanes["rust"].index(20), lanes["rust"].index(42))
        self.assertEqual(lanes["source"], (5,))

    def test_aggregate_requires_every_exact_revision(self):
        # Execute the actual embedded Python with synthetic GitHub needs.
        body = ci.TRIAL.read_text().split("python3 - <<'PYTHON'\n")[1].split("\n          PYTHON")[0]
        expected = "a" * 40
        lanes = {name: {"result": "success", "outputs": {"sha": expected}}
                 for name in ci.LANES}

        def passed(inputs):
            env = dict(os.environ, EXPECTED_SHA=expected, LANES=json.dumps(inputs))
            result = subprocess.run([sys.executable, "-I", "-c", textwrap.dedent(body)],
                                    capture_output=True, env=env, timeout=10)
            return result.returncode == 0

        self.assertTrue(passed(lanes))
        self.assertFalse(passed({name: row for name, row in lanes.items() if name != "source"}))
        self.assertFalse(passed({**lanes, "extra": lanes["web"]}))
        for result in ["cancelled", "failure", "skipped"]:
            self.assertFalse(passed({**lanes, "web": {**lanes["web"], "result": result}}))
        for outputs in [{}, {"sha": "b" * 40}]:
            self.assertFalse(passed({**lanes, "registry": {**lanes["registry"], "outputs": outputs}}))


if __name__ == "__main__":
    unittest.main()
