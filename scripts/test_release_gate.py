"""Run the publication guard against a disposable, local-only Git remote."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import release_gate as gate


class GateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = dict(PATH=os.environ["PATH"], HOME=tmp.name, GIT_CONFIG_NOSYSTEM="1",
                        GIT_ALLOW_PROTOCOL="file")
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Local fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("remote", "add", "origin", ".")
        self.write_version("0.23.0")
        self.git("add", "Cargo.toml")
        self.git("commit", "-qm", "Release fixture")
        self.sha = self.git("rev-parse", "HEAD")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, env=self.env, text=True).strip()

    def write_version(self, version):
        (self.root / "Cargo.toml").write_text(f'[workspace.package]\nversion = "{version}"\n')

    def check(self, expected, **kwargs):
        output = self.root / "action-output"
        output.write_text("")
        env = dict(self.env, GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_REF=gate.MAIN,
                   GITHUB_SHA=self.sha, EXPECTED_SHA=self.sha, GITHUB_OUTPUT=str(output))
        env.update(kwargs)
        run = subprocess.run([sys.executable, gate.__file__], cwd=self.root, env=env,
                             text=True, capture_output=True, timeout=15)
        if expected is None:
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual(output.read_text(), "")
        else:
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(output.read_text(), "publish=" + str(expected).lower() + "\n")

    def test_push_never_publishes(self):
        for version in ("0.22.0", "0.23.0-rc.1", "0.23.0", "1.0.0"):
            self.write_version(version)
            self.check(False, GITHUB_EVENT_NAME="push", EXPECTED_SHA="")

    def test_manual_dispatch_and_retry_before_tag(self):
        self.check(True)
        self.check(True)

    def test_wrong_event_branch_sha_or_checkout(self):
        wrong = "f" * 40
        for case in (dict(GITHUB_EVENT_NAME="release"), dict(GITHUB_REF="refs/heads/topic"),
                     dict(EXPECTED_SHA=""), dict(EXPECTED_SHA=self.sha[:12]),
                     dict(EXPECTED_SHA=wrong), dict(EXPECTED_SHA=wrong, GITHUB_SHA=wrong)):
            with self.subTest(case=case):
                self.check(None, **case)

    def test_reject_prerelease_or_malformed_version(self):
        for version in ("0.23.0-rc.1", "0.23.0+draft", "0.23", "00.23.0"):
            self.write_version(version)
            self.check(None)

    def test_changed_tracked_source_after_checkout(self):
        self.write_version("0.24.0")
        self.check(None)

    def test_remote_main_moved_while_waiting(self):
        self.check(True)
        self.git("commit", "-qm", "Later change", "--allow-empty")
        self.git("checkout", "-q", "--detach", self.sha)
        self.check(None)

    def test_duplicate_dispatch_is_no_op(self):
        for flags in ([], ["-a", "-m", "Annotated"]):
            self.git("tag", *flags, "v0.23.0")
            self.check(False)
            self.git("tag", "-d", "v0.23.0")

    def test_conflicting_tag_or_unavailable_remote_fails_closed(self):
        self.git("checkout", "-q", "--detach")
        self.git("commit", "-qm", "Different revision", "--allow-empty")
        self.git("tag", "v0.23.0")
        self.git("checkout", "-q", self.sha)
        self.check(None)
        self.git("remote", "remove", "origin")
        self.check(None)
