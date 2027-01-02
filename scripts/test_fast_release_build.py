"""Offline tests for the diagnostic workflow. No network or Cargo builds."""

import json
from pathlib import Path
import shutil
import struct
import sys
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

    def test_stage_only_matching_arm_archive_and_receipt(self):
        folder = self.root / "cold"
        folder.mkdir()
        archive = folder / f"adler-{TARGET}.tar.gz"
        receipt = folder / f"check-{TARGET}.json"
        archive.write_bytes(b"archive")
        receipt.write_text("{}")
        (folder / "debug").touch()
        cold = dict(mode="cold", complete=True, binary_sha256="bin", archive_sha256="tar")
        warm = dict(cold, mode="dependencies", binary_sha256="changed")
        data = dict(target=TARGET, commit=SHA, version="0.24.0-rc.1",
                    transport="local", builds=[cold, warm])
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            trial.stage_arm_trial(self.root, self.root, data)
        warm["binary_sha256"] = "bin"
        with patch.object(trial, "verify_archive", return_value=("other", "bin")):
            with self.assertRaisesRegex(ValueError, "mismatch"):
                trial.stage_arm_trial(self.root, self.root, data)
        with patch.object(trial, "verify_archive", return_value=("tar", "bin")) as verify:
            trial.stage_arm_trial(self.root, self.root, data)
            verify.assert_called_once_with(archive, {}, TARGET, SHA, data["version"])
        self.assertEqual({p.name for p in (self.root / "arm-trial").iterdir()},
                         {archive.name, receipt.name})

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

    def test_windows_link_option_only_for_final_binary(self):
        for target, enabled in ((TARGET, False), (trial.WINDOWS, False), (trial.WINDOWS, True)):
            for mode in ("cold", "dependencies"):
                plan = dict(target=target, brepro=enabled, feature="impersonate")
                with patch.object(trial.subprocess, "run", side_effect=InterruptedError) as run:
                    with self.assertRaises(InterruptedError):
                        trial.build(plan, self.root, mode, None, {})
                args = run.call_args.args[0]
                self.assertEqual(args[:2], ["cargo", "rustc" if enabled else "build"])
                self.assertEqual(args[args.index("--bin") + 1], "adler")
                self.assertEqual("--offline" in args, mode != "cold")
                if enabled:
                    self.assertEqual(args[-3:], ["--", "-C", "link-arg=/Brepro"])
                else:
                    self.assertNotIn("link-arg=/Brepro", args)
        for target, options in ((TARGET, {}), (trial.WINDOWS, dict(split=True)),
                                (trial.WINDOWS, dict(resume=True)), (trial.WINDOWS, dict(downloads=True))):
            with self.assertRaisesRegex(ValueError, "Windows"):
                trial.trial(target, SHA, self.root, windows_repro=True, **({"downloads": False} | options))

    def windows_trial(self, *, corrupt=False, miss=False):
        def fake(plan, root, mode, previous, row):
            if mode == "cold":
                (root / "cargo").mkdir()
                self.assertFalse((root / "dependencies").exists())
            (root / mode).mkdir()
            self.fake_build(plan, root, mode, previous, row)
            candidate = plan.get("brepro", False)
            cold = mode == "cold"
            row.update(binary_sha256=mode if not candidate or corrupt else "fixed",
                       archive_sha256=mode, dependency_misses=int(cold or (candidate and miss)),
                       dependency_hits=int(not cold), pe=dict(outside_timestamp_sha256="same"))

        workspace = json.dumps({"packages": [{"name": "core", "id": "core"}],
                                "workspace_members": ["core"]})
        directory = self.root / "trial"
        with (patch.object(trial, "output", side_effect=[workspace, f"host: {trial.WINDOWS}", SHA, "cargo"]),
              patch.object(trial.subprocess, "run"), patch.object(trial, "build", fake),
              patch("builtins.print")):
            trial.trial(trial.WINDOWS, SHA, directory, False, windows_repro=True)
        return json.loads((directory / "trial.json").read_bytes())

    def test_windows_uses_independent_pairs_and_checks_full_hash(self):
        data = self.windows_trial()
        self.assertFalse(data["binary_identical"])
        self.assertTrue(data["windows_repro"]["binary_identical"])
        for pair in (data, data["windows_repro"]):
            self.assertTrue(pair["complete"])
            self.assertEqual([b["mode"] for b in pair["builds"]], ["cold", "dependencies"])
            self.assertGreater(pair["restore_ns"], 0)
        for option, reason in (("corrupt", "non-reproducible"), ("miss", "dependency reuse")):
            shutil.rmtree(self.root / "trial")
            with self.assertRaisesRegex(ValueError, reason):
                self.windows_trial(**{option: True})
            data = json.loads((self.root / "trial/trial.json").read_bytes())
            self.assertFalse(data["complete"])
            self.assertFalse(data["windows_repro"]["complete"])
            self.assertEqual(len(data["windows_repro"]["builds"]), 2)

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

    def intel_trial(self, *, corrupt=False):
        def fake(plan, root, mode, previous, row):
            self.fake_build(plan, root, mode, previous, row)
            units = row.setdefault("codegen_units", 1)
            binary = trial.binary_path(root, trial.INTEL)
            if mode != "cold":
                binary.parent.mkdir(parents=True)
                binary.write_text("bad" if corrupt and row.get("pair") == 2 else str(units))
                (root / "target" / "deps").write_bytes(b"changed")
            row.update(binary_sha256=str(units) if mode == "cold" else binary.read_text(),
                       dependency_misses=0, dependency_hits=1)

        workspace = json.dumps({"packages": [{"name": "core", "id": "core"}],
                                "workspace_members": ["core"]})
        directory = self.root / "trial"
        outputs = [workspace, f"host: {trial.INTEL}", SHA, "cargo", "sdk", "cc"]
        with (patch.object(trial, "output", side_effect=outputs),
              patch.object(trial.subprocess, "run"), patch.object(trial, "build", fake),
              patch.object(trial, "install_timer"), patch.object(trial, "intel_runtime") as runtime,
              patch.object(trial.time, "sleep") as sleep,
              patch("builtins.print")):
            trial.trial(trial.INTEL, SHA, directory, False, intel="thin")
        sleep.assert_called_once_with(35)
        self.assertEqual([c.kwargs.get("control", False) for c in runtime.call_args_list], [False, True])
        for invocation in runtime.call_args_list:
            self.assertEqual(invocation.args[-1], {1: "1", 4: "4"})
        return json.loads((directory / "trial.json").read_bytes())

    def test_intel_reuses_the_same_snapshot_for_each_rebuild(self):
        data = self.intel_trial()
        self.assertTrue(data["complete"])
        warm = [data["builds"][1], *data["variants"]]
        self.assertEqual([(r["pair"], r["codegen_units"]) for r in warm],
                         [(1, 1), (1, 4), (2, 4), (2, 1), (3, 1), (3, 4)])
        for row in warm:
            self.assertEqual(row["snapshot_sha256"], data["snapshot_sha256"])
            self.assertTrue(row["complete"])
            self.assertGreater(row["restore_ns"], 0)
        data["builds"][1]["dependency_misses"] = 1
        with self.assertRaisesRegex(ValueError, "control"):
            trial.compare_intel({}, self.root, self.root / "trial", None, data)

    def test_intel_rejects_different_bytes_with_unchanged_settings(self):
        with self.assertRaisesRegex(ValueError, "non-reproducible"):
            self.intel_trial(corrupt=True)
        data = json.loads((self.root / "trial/trial.json").read_bytes())
        self.assertFalse(data["complete"])
        self.assertFalse(data["variants"][-1]["complete"])

    def test_intel_history_is_diagnostic_and_requires_matching_responses(self):
        with patch.object(sys, "path", [str(trial.ROOT / "bench/runtime"), *sys.path]):
            import history08
            import paired24
        plan = dict(commit=SHA, version="0.24.0", feature="impersonate")
        hashes = {}
        for units in (1, 4):
            path = self.root / f"adler-{units}"
            path.write_text(str(units))
            hashes[units] = trial.digest(path)

        def simulate(paths, folder, args, *, validate, binding):
            self.assertFalse(args.isolated)
            self.assertEqual((args.rounds, args.warmup, args.samples), (3, 3, 41))
            control = folder.name == "runtime_control"
            self.assertEqual(binding["codegen_units"], {"baseline": 1, "candidate": 1 if control else 4})
            self.assertEqual(paths["baseline"] == paths["candidate"], control)
            banner = "\n".join(trial.metadata(trial.INTEL, "0.24.0", SHA, "impersonate"))
            validate({k: dict(version=banner, sha256=trial.digest(p)) for k, p in paths.items()})
            samples = {arm: {op: [{"total_ns": ns}] * 41 for op in history08.OPERATIONS}
                       for arm, ns in (("baseline", 100), ("candidate", 111))}
            return dict(complete=True, timeouts=0, fixture=paired24.FIXTURE,
                        response_sha256=responses, rounds=[dict(round=i, samples=samples) for i in (1, 2, 3)])

        data = {}
        with patch.object(history08, "compare", side_effect=simulate):
            responses = paired24.RESPONSES
            trial.intel_runtime(plan, self.root, data, hashes)
            self.assertEqual(len(data["runtime"]["comparisons"]), 12)
            self.assertEqual(data["runtime"]["comparisons"][0]["missed"], ["median", "p95"])
            trial.intel_runtime(plan, self.root, data, hashes, control=True)
            self.assertIsNot(data["runtime"], data["runtime_control"])
            self.assertEqual(len(data["runtime_control"]["comparisons"]), 12)
            (self.root / "runtime").rmdir()
            responses = {}
            with self.assertRaisesRegex(ValueError, "inconsistent"):
                trial.intel_runtime(plan, self.root, data, hashes)
            (self.root / "adler-1").write_text("altered")
            with self.assertRaisesRegex(ValueError, "before execution"):
                trial.intel_runtime(plan, self.root, data, hashes)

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
        self.assertIn("github.event_name == 'pull_request' && matrix.target == 'x86_64-pc-windows-msvc'", text)
        self.assertIn('if [[ "$WINDOWS_TRIAL" == true ]]; then args+=(--windows-repro)', text)
        self.assertNotIn("actions/cache", text)
        self.assertNotIn("write", text)
        self.assertNotIn("secrets.", text)


if __name__ == "__main__":
    unittest.main()
