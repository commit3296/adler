"""Run the trial's receipt step against synthetic local CodeQL output."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest
import zipfile


FLOW = (Path(__file__).resolve().parents[1] / ".github/workflows/fast-release-analysis.yml").read_text()
STEP = textwrap.dedent(FLOW.split("python3 -I - <<'PY'\n")[1].split("\n          PY")[0])


class AnalysisTrialTests(unittest.TestCase):
    def test_analysis_scope_and_cache_isolation(self):
        self.assertIn("queries: security-extended", FLOW)
        self.assertIn("upload: never", FLOW)
        self.assertIn("upload-database: false", FLOW)
        self.assertIn("steps: *analysis_steps", FLOW)
        self.assertIn("prefix-key: codeql-trial-v1-${{ github.run_id }}-${{ runner.arch }}-${{ github.job }}", FLOW)
        self.assertIn("workspaces: \". -> ../trial-cargo\"", FLOW)
        self.assertIn("github.event_name == 'pull_request' &&", FLOW)
        for disabled in ("cache-bin", "cache-workspace-crates", "cache-all-crates"):
            self.assertIn(f"{disabled}: false", FLOW)
        for token in ("skip-queries", ": write", "pull_request_target", "continue-on-error"):
            self.assertNotIn(token, FLOW)

    def test_architecture_trial_preserves_the_independent_x64_control(self):
        self.assertIn("tools: linked", FLOW)
        self.assertEqual(FLOW.count("runs-on: ubuntu-24.04\n"), 2)
        self.assertEqual(FLOW.count("steps: *analysis_steps"), 3)
        self.assertEqual(FLOW.count("if: github.job != 'timing'"), 2)
        arm = FLOW.split("\n  arm:\n")[1].split("\n  arm_plain:\n")[0]
        for check in ("if: *trial_pr", "runs-on: ubuntu-24.04-arm", "steps: *analysis_steps"):
            self.assertIn(check, arm)
        self.assertIn("needs: [timing, cached]", FLOW)
        self.assertIn("needs: [cached, arm]", FLOW)
        self.assertIn("TRIAL: ${{ needs.arm.outputs.digest }}", FLOW)
        self.assertIn("CONTROL: ${{ needs.cached.outputs.digest }}", FLOW)
        self.assertIn("lscpu", FLOW)

    def test_only_the_new_arm_job_changes_trap_encoding(self):
        option = "CODEQL_EXTRACTOR_RUST_OPTION_TRAP_COMPRESSION"
        self.assertEqual(FLOW.count(option), 1)
        plain = FLOW.split("\n  arm_plain:\n")[1].split("\n  compare:\n")[0]
        for check in ("if: *trial_pr", "runs-on: ubuntu-24.04-arm", "steps: *analysis_steps",
                      "outputs: *analysis_outputs", option + ": none"):
            self.assertIn(check, plain)
        check = FLOW.split("\n  compare_compression:\n")[1].split("\n  packages:\n")[0]
        self.assertIn("needs: [arm, arm_plain]", check)
        self.assertIn("CONTROL: ${{ needs.arm.outputs.digest }}", check)
        self.assertIn("TRIAL: ${{ needs.arm_plain.outputs.digest }}", check)
        self.assertIn('"$CONTROL" =~ ^[a-f0-9]{64}$ && "$CONTROL" == "$TRIAL"', check)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / "trial-sarif").mkdir()
        (self.root / "results").mkdir()
        (self.root / "results/query.bqrs").touch()
        (self.root / "dep.rmeta").write_bytes(b"metadata")
        (self.root / "input.rs").write_text("fn main() {}")

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

        git("init", "-q")
        git("add", "input.rs")
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "--no-gpg-sign", "-qm", "fixture")
        self.head = git("rev-parse", "HEAD")

    def receipt(self, *, job="timing", rule="one", source="original", results=None,
                revision=None, success=True):
        run = {"tool": {"driver": {"name": "CodeQL", "rules": [{"id": rule}]}},
               "results": results or []}
        (self.root / "trial-sarif/rust.sarif").write_text(json.dumps({"runs": [run]}))
        with zipfile.ZipFile(self.root / "src.zip", "w") as archive:
            archive.writestr(str(self.root / "input.rs").lstrip("/"), source)
        output = self.root / "out"
        output.write_text("")
        env = dict(os.environ, CACHE_HIT="true", GITHUB_JOB=job, REVISION=revision or self.head,
                   RUNNER_TEMP=str(self.root), DB=str(self.root), GITHUB_OUTPUT=str(output),
                   CODEQL_EXTRACTOR_RUST_OPTION_CARGO_TARGET_DIR=str(self.root))
        result = subprocess.run([sys.executable, "-I", "-c", STEP], cwd=self.root, env=env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        self.assertNotIn("private-message", result.stdout + result.stderr)
        value = output.read_text().strip()
        if success:
            self.assertRegex(value, "^digest=[a-f0-9]{64}$")
        else:
            self.assertEqual(value, "")
        return value

    def test_equal_inputs_and_drift(self):
        control = self.receipt()
        self.assertEqual(control, self.receipt(job="cached"))
        self.assertEqual(control, self.receipt(job="arm"))
        self.assertEqual(control, self.receipt(job="arm_plain"))
        (self.root / "dep.rmeta").rename(self.root / "dep.rlib")
        self.assertEqual(control, self.receipt(job="cached"))
        self.assertNotEqual(control, self.receipt(rule="other"))
        self.assertNotEqual(control, self.receipt(source="changed"))
        self.assertNotEqual(control, self.receipt(results=[{"message": {"text": "private-message"}}]))
        (self.root / "results/query.bqrs").rename(self.root / "results/other.bqrs")
        self.assertNotEqual(control, self.receipt())

    def test_reject_missing_evidence_and_wrong_revision(self):
        self.receipt(revision="0" * 40, success=False)
        (self.root / "dep.rmeta").unlink()
        self.receipt(job="cached", success=False)
        self.receipt(job="arm", success=False)
        self.receipt(job="arm_plain", success=False)
        (self.root / "results/query.bqrs").unlink()
        self.receipt(success=False)

    def test_even_symmetric_loss_of_tracked_rust_input_fails(self):
        (self.root / "second.rs").write_text("fn additional() {}")
        subprocess.run(["git", "add", "second.rs"], cwd=self.root, check=True)
        for job in ("timing", "cached", "arm", "arm_plain"):
            self.receipt(job=job, success=False)


if __name__ == "__main__":
    unittest.main()
