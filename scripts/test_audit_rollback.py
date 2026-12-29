"""Offline checks of version and failure gates in the release rehearsal."""
from pathlib import Path
from subprocess import CompletedProcess
import unittest

from audit_ephemeral import isolated_env
from audit_rollback import check_pair, check_rejection


class RollbackTests(unittest.TestCase):
    def test_release_pairs_are_exact(self):
        for version in ("0.21.0-rc.1", "0.21.0"):
            self.assertTrue(check_pair(["adler 0.20.0", "adler " + version]))
        for version in ("0.22.0-rc.1", "0.22.0"):
            self.assertTrue(check_pair(["adler 0.21.0", "adler " + version]))
        for version in ("0.22.0-rc.10", "0.22.1", "0.21.0", "0.22.0-alpha"):
            with self.assertRaises(ValueError):
                check_pair(["adler 0.21.0", "adler " + version])
        self.assertFalse(check_pair(["adler 0.19.0", "adler 0.20.0"]))
        for version in ("0.20.0", "0.21.01", "0.21.0-rc.10", "0.21.0-alpha"):
            with self.subTest(version=version), self.assertRaises(ValueError):
                check_pair(["adler 0.20.0", "adler " + version])

    def test_incompatible_replay_must_fail_without_a_report(self):
        reason = "unsupported manifest or interpretation"
        error = "incomplete replay: " + reason
        check_rejection(CompletedProcess([], 2, "", error), reason)
        for code, out, err in [(2, "{}", error), (0, "", error), (-9, "", error), (2, "", "IO")]:
            with self.assertRaises(RuntimeError):
                check_rejection(CompletedProcess([], code, out, err), reason)

    def test_isolate_storage_locations(self):
        root = Path("isolated")
        env = isolated_env(root)
        for key in ("HOME", "USERPROFILE", "XDG_CACHE_HOME", "TMPDIR", "LOCALAPPDATA"):
            self.assertEqual(env[key], str(root))
