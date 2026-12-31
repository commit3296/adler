"""Offline tests for the diagnostic workflow. No network or Cargo builds."""

import json
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch

import fast_release_build as trial
import fast_release_rustc as timer


TARGET = "aarch64-apple-darwin"
SHA = "a" * 40


def artifact(package, fresh):
    return json.dumps({"reason": "compiler-artifact", "fresh": fresh, "package_id": package,
                       "target": {"kind": ["lib"]}})


class NativeTrial(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_require_full_sha_and_native_toolchain(self):
        for target, feature in trial.TARGETS.items():
            host = f"rustc\nhost: {target}"
            actual = trial.banner(target, SHA, "0.24.0-rc.1", SHA, host)
            self.assertEqual(actual or "<default>", feature)
            for expected, compiler in [(SHA[:12], host), ("b" * 40, host), (SHA, "host: other")]:
                with self.assertRaises(ValueError):
                    trial.banner(target, expected, "0.24.0", SHA, compiler)

    def test_diagnostic_distinguishes_timestamp_and_section_changes(self):
        binary = self.root / "test.exe"
        data = bytearray(160)
        data[:2] = b"MZ"
        struct.pack_into("<I", data, 60, 64)
        data[64:68] = b"PE\0\0"
        struct.pack_into("<HI", data, 70, 1, 123)
        data[88:93] = b".text"
        struct.pack_into("<II", data, 104, 32, 128)
        binary.write_bytes(data)
        original = trial.pe_diagnostics(binary)
        self.assertEqual(original["sections"][0]["name"], ".text")
        self.assertEqual(binary.read_bytes(), data)
        data[72] += 1
        binary.write_bytes(data)
        self.assertEqual(trial.pe_diagnostics(binary), dict(original, coff_timestamp=124))
        data[128] += 1
        binary.write_bytes(data)
        changed = trial.pe_diagnostics(binary)
        for field in ("outside_timestamp_sha256", "sections"):
            self.assertNotEqual(original[field], changed[field])
        binary.write_bytes(data[:-1])
        with self.assertRaises(ValueError):
            trial.pe_diagnostics(binary)

    def test_web_bytes(self):
        self.root.joinpath("index.html").write_bytes(b"page")
        self.root.joinpath("bundle.js").write_bytes(b"code")
        binary = self.root / "app"
        binary.write_bytes(b"page:code")
        self.assertIn("bundle.js", trial.assets(binary, self.root))
        self.root.joinpath("bundle.js").write_bytes(b"updated")
        with self.assertRaisesRegex(ValueError, "embedded"):
            trial.assets(binary, self.root)

    def test_only_third_party_dependencies_can_be_reused(self):
        clean = [artifact("core", False), artifact("server", False)]
        reused = [artifact("core", False), artifact("server", True)]
        workspace = {"core", "server"}
        for mode in ("cold", "downloads", "dependencies"):
            dependency = artifact("external", mode == "dependencies")
            measured = trial.inspect_build(clean + [dependency], workspace, mode)
            self.assertEqual(measured["workspace_rebuilt"], 2)
            for bad in [clean, clean[:1] + [dependency], reused + [dependency],
                        clean + [artifact("external", mode != "dependencies")]]:
                with self.assertRaises(ValueError):
                    trial.inspect_build(bad, workspace, mode)

    @staticmethod
    def fake_build(plan, root, mode, previous, row):
        if mode == "cold":
            (root / "target").mkdir()
            (root / "target" / "deps").write_bytes(b"dependency")
        else:
            if (root / "target" / "deps").read_bytes() != b"dependency":
                raise AssertionError("cache restore")
        row["web_sha256"] = {"index.html": "sample"}

    def exercise(self, **options):
        workspace = json.dumps({"packages": [{"name": "core", "id": "core"}],
                                "workspace_members": ["core"]})
        with (patch.object(trial, "output", side_effect=[workspace, f"host: {TARGET}", SHA, "cargo"]),
              patch.object(trial.subprocess, "run"), patch.object(trial, "build", self.fake_build),
              patch("builtins.print")):
            trial.trial(TARGET, SHA, self.root / "trial", True, **options)

    def test_local_and_remote_round_trips(self):
        for remote in (False, True):
            self.exercise(split=remote)
            directory = self.root / "trial"
            receipt = directory / "trial.json"
            if remote:
                partial = json.loads(receipt.read_bytes())
                self.assertTrue(partial["pending"])
                self.assertFalse(partial["complete"])
                (directory / "returned").mkdir()
                shutil.copyfile(directory / "deps.tar", directory / "returned/deps.tar")
                self.exercise(resume=True)
            data = json.loads(receipt.read_bytes())
            self.assertTrue(data["complete"])
            self.assertEqual([r["mode"] for r in data["builds"]], ["cold", "dependencies", "downloads"])
            self.assertFalse((directory / "scratch").exists())
            with self.assertRaisesRegex(ValueError, "producer"):
                self.exercise(resume=True)
            shutil.rmtree(directory)

    def test_failed_restore_retains_incomplete_receipt(self):
        self.exercise(split=True)
        directory = self.root / "trial"
        (directory / "returned").mkdir()
        (directory / "returned/deps.tar").write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.exercise(resume=True)
        receipt = json.loads((directory / "trial.json").read_bytes())
        self.assertFalse(receipt["complete"])
        self.assertFalse(receipt["pending"])
        self.assertEqual(len(receipt["builds"]), 1)

    def test_intel_only_overrides_workspace_codegen(self):
        plan = dict(intel="thin", members={"core": "adler-core", "cli": "adler-cli"})
        env, args = {}, []
        trial.instrument(plan, self.root, self.root / "8", {"codegen_units": 8}, env, args)
        self.assertEqual(args, ["--config", "profile.release.package.adler-core.codegen-units=8",
                                "--config", "profile.release.package.adler-cli.codegen-units=8"])
        self.assertIn("RUSTC_WORKSPACE_WRAPPER", env)
        for target, options in ((TARGET, {}), (trial.INTEL, dict(split=True)),
                                (trial.INTEL, dict(resume=True))):
            with self.assertRaisesRegex(ValueError, "Intel"):
                trial.trial(target, SHA, self.root, False, intel="thin", **options)

    def test_intel_timings_require_requested_flags_and_nested_link(self):
        row = dict(codegen_units=8, cargo_ns=20)
        for name in ("adler", "adler_core", "adler_mcp", "adler_server", "link"):
            flags = ["codegen-units=8", "lto=thin"]
            (self.root / (name + ".json")).write_text(json.dumps(dict(flags=flags, ns=10)))
        self.assertEqual(trial.read_timings(self.root, row, "thin")["link"], 10)
        with self.assertRaisesRegex(ValueError, "LTO"):
            trial.read_timings(self.root, row, "off")
        with self.assertRaisesRegex(ValueError, "codegen"):
            trial.read_timings(self.root, dict(row, codegen_units=16), "thin")
        (self.root / "link.json").write_text('{"ns":11}')
        with self.assertRaisesRegex(ValueError, "nested"):
            trial.read_timings(self.root, row, "thin")

    def test_only_cli_passes_through_cc_timer(self):
        for name in ("adler", "adler_core"):
            args = ["rustc", "--target", trial.INTEL, "--crate-name", name,
                    "--crate-type", "bin" if name == "adler" else "lib",
                    "-C", "codegen-units=8", "-Clto=thin"]
            with patch.dict("os.environ", ADLER_TIMER_LINKER="/test/cc"), patch.object(timer, "timed") as call:
                timer.main(list(args))
            expected = args + (["-C", "linker=/test/cc"] if name == "adler" else [])
            call.assert_called_once_with(expected, name, flags=["codegen-units=8", "lto=thin"])

    def test_intel_reuses_the_same_snapshot_for_each_rebuild(self):
        def fake(plan, root, mode, previous, row):
            self.fake_build(plan, root, mode, previous, row)
            row.update(binary_sha256="control", dependency_misses=0, dependency_hits=1)
            if "codegen_units" in row:
                row["binary_sha256"] = str(row["codegen_units"])
                (root / "target" / "deps").write_bytes(b"changed")

        workspace = json.dumps({"packages": [{"name": "core", "id": "core"}],
                                "workspace_members": ["core"]})
        directory = self.root / "trial"
        outputs = [workspace, f"host: {trial.INTEL}", SHA, "cargo", "sdk", "cc"]
        with (patch.object(trial, "output", side_effect=outputs),
              patch.object(trial.subprocess, "run"), patch.object(trial, "build", fake),
              patch.object(trial, "install_timer"), patch("builtins.print")):
            trial.trial(trial.INTEL, SHA, directory, False, intel="thin")
        data = json.loads((directory / "trial.json").read_bytes())
        self.assertTrue(data["complete"])
        self.assertEqual([r["codegen_units"] for r in data["variants"]], [8, 16])
        for row in data["variants"]:
            self.assertEqual(row["snapshot_sha256"], data["snapshot_sha256"])
            self.assertTrue(row["complete"])
            self.assertGreater(row["restore_ns"], 0)
        data["builds"][1]["dependency_misses"] = 1
        with self.assertRaisesRegex(ValueError, "control"):
            trial.compare_intel({}, self.root, directory, None, data)

    def test_workflow_scope(self):
        text = (trial.ROOT / ".github/workflows/fast-release-build.yml").read_text()
        self.assertEqual(text.count("- target: "), len(trial.TARGETS))
        for target in trial.TARGETS:
            self.assertIn("- target: " + target, text)
        self.assertIn("github.event.pull_request.head.repo.full_name == github.repository", text)
        self.assertIn("github.head_ref == 'fast-release/stages-1-5'", text)
        self.assertIn("github.base_ref == 'release/v0.24.0-rc.1'", text)
        self.assertIn("artifact-ids: ${{ steps.transfer.outputs.artifact-id }}", text)
        self.assertIn("github.event_name == 'pull_request' && matrix.target == 'x86_64-apple-darwin'", text)
        self.assertIn('if [[ "$INTEL_TRIAL" == true ]]; then args+=(--intel thin)', text)
        self.assertNotIn("actions/cache", text)
        self.assertNotIn("write", text)
        self.assertNotIn("secrets.", text)


if __name__ == "__main__":
    unittest.main()
