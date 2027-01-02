"""End-to-end shadow checks with synthetic archives and offline raw Q12 inputs."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

import fast_release_gate as gate
from release_archive import DOCUMENTS, build
from verify_release_set import transition24
from test_paired24 import campaign


SHA = "c" * 40
DOCS = "d" * 40
VERSION = "0.24.0"


def write(path, value):
    raw = json.dumps(value).encode()
    path.write_bytes(raw)
    return sha256(raw).hexdigest()


def run(number, filename, event="push"):
    return dict(repository=gate.REPO, ref=gate.MAIN, sha=SHA, workflow=".github/workflows/" + filename,
                event=event, conclusion="success", run_id=number, attempt=1)


def crate(path, name, sha=SHA, dirty=False):
    git = dict(sha1=sha)
    if dirty:
        git["dirty"] = True
    with tarfile.open(path, "w:gz") as archive:
        for key, value in (
            ("Cargo.toml", f'[package]\nname="{name}"\nversion="{VERSION}"'),
            (".cargo_vcs_info.json", json.dumps(dict(git=git, path_in_vcs=name))),
        ):
            entry = tarfile.TarInfo(f"{path.stem}/{key}")
            entry.size = len(value.encode())
            archive.addfile(entry, BytesIO(value.encode()))
    return gate.paired24.sha(path)


def q12(root, label, binary_digest, miss=False):
    p = gate.paired24
    manifest, reads, saves, production = campaign()
    manifest["run_id"] = label
    manifest["server_identity"]["candidate"]["version"] = VERSION
    cli = manifest["binaries"]["candidate"]
    cli.update(version=cli["version"].replace("-rc.1", ""), sha256=binary_digest)
    if miss:
        for row in reads["rounds"][0]["samples"]["candidate"]["cold_get"][-3:]:
            row.update(total_ns=110001, total_ms=.110001, ended_ns=110002)
    folder = root / label
    series = folder / "series"
    series.mkdir(parents=True, exist_ok=True)
    for key, value in (("reads", reads), ("saves", saves), ("production", production)):
        value["binding"] = p.bind(manifest, key)
        write(series / f"{key}.json", value)
    for pin in (folder / "manifest.json", series / "before.json", series / "after.json"):
        write(pin, manifest)
    write(series / "budget.json", p.budget(manifest, reads, saves, production))
    return dict(manifest_sha256=p.digest(manifest), binary_sha256=binary_digest,
                run_id=label, powered=True, isolated=True)


class ShadowChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        self.approval = dict(schema=1, approved=True, repository=gate.REPO, ref=gate.MAIN, sha=SHA,
                             version=VERSION, docs_sha=DOCS, dispatch_id=11, attempt=2)
        self.evidence = data = dict(
            schema=1, producer=run(42, "release.yml", "workflow_dispatch"),
            checks={name: run(n, path) for n, (name, path) in enumerate(gate.CHECKS.items(), 1)},
            docs=dict(repository=gate.REPO + "-docs", sha=DOCS, source_sha=SHA, version=VERSION,
                      pages_id=77, links_id=78, pages="success", links="success"),
            targets={}, crates=dict(sha256={}, tracked_clean=True, contents_verified=True))
        data["producer"]["attempt"] = 2
        (root / "crates").mkdir()
        for name in gate.CRATES:
            data["crates"]["sha256"][name] = crate(
                root / "crates" / f"{name}-{VERSION}.crate", name, dirty=name == "adler-server")
        archives = root / "archives"
        for name in DOCUMENTS:
            (root / name).write_text(name)
        for i, (target, features) in enumerate(gate.TARGETS.items()):
            binary = root / "adler"
            binary.write_bytes(target.encode())
            binary.chmod(0o755)
            path = build(target, binary, archives, root)
            digest = gate.paired24.sha(path)
            receipt = dict(commit=SHA, version=VERSION, target=target, features=features,
                           archive=path.name, sha256=digest, binary_sha256=gate.paired24.sha(binary),
                           unpacked_version_checked=True, coverage_schema=2, report_schema=6,
                           redacted_report_checked=True, incomplete_report_checked=True,
                           upgrade=transition24(VERSION, target))
            write(archives / f"check-{target}.json", receipt)
            data["targets"][target] = dict(job_id=i + 50, artifact_id=i + 70, run_id=42,
                                           attempt=2 if target == gate.paired24.TARGET else 1,
                                           artifact_name="release-" + target, conclusion="success",
                                           features=features, archive_sha256=digest)
        self.native = sha256(gate.paired24.TARGET.encode()).hexdigest()
        data["q12"] = dict(local=q12(root, "local", "1" * 64), native=q12(root, "native", self.native))

    def args(self):
        self.approval["evidence_sha256"] = write(self.root / "evidence.json", self.evidence)
        pin = write(self.root / "approval.json", self.approval)
        return ["review", str(self.root), "--main-sha", SHA, "--docs-sha", DOCS, "--version", VERSION,
                "--dispatch-id", "11", "--attempt", "2", "--approval-sha256", pin]

    def check(self, expected="block", *, args=None, legacy="allow"):
        output = StringIO()
        with redirect_stdout(output):
            code = gate.main([*(args or self.args()), "--legacy", legacy])
        result = json.loads(output.getvalue())
        self.assertEqual(expected, result["decision"], result)
        self.assertEqual(code, int(expected == "block"))
        self.assertEqual(result["mode"], "shadow")
        return result

    def test_valid_single_target_retry_never_overrides_existing_gate(self):
        for legacy in ("allow", "skip", "block"):
            self.assertEqual(self.check(legacy, legacy=legacy)["evidence"], "pass")

    def test_replayed_approval_or_changed_inputs(self):
        for key, value in (("attempt", 1), ("dispatch_id", 9), ("sha", "b" * 40),
                           ("version", "0.24.0-rc.1"), ("approved", 1)):
            with self.subTest(key=key):
                old = self.approval[key]
                self.approval[key] = value
                self.check()
                self.approval[key] = old
        args = self.args()
        (self.root / "evidence.json").write_bytes(b"{}")
        self.check(args=args)
        (self.root / "approval.json").write_bytes(b"{}")
        self.check(args=args)

    def test_untrusted_source_or_stale_checks(self):
        data = self.evidence
        ci = data["checks"]["Analyze (rust)"]
        producer = data["producer"]
        rows = list(data["targets"].values())
        for obj, key, value in [
            (producer, "repository", "someone/adler"), (producer, "event", "pull_request"),
            (producer, "ref", "refs/heads/topic"), (producer, "workflow", ".github/workflows/ci.yml"),
            (producer, "sha", "f" * 40), (ci, "conclusion", "skipped"), (ci, "sha", "a" * 40),
            (data["docs"], "sha", "a" * 40), (data["docs"], "pages", "failure"),
            (data["crates"], "tracked_clean", False), (data["crates"], "contents_verified", False),
            (rows[0], "features", "<default>"), (rows[0], "run_id", 43),
            (rows[0], "attempt", 3), (rows[0], "job_id", True),
            (rows[0], "artifact_id", rows[1]["artifact_id"]), (rows[0], "archive_sha256", "0" * 64),
            (data["q12"]["local"], "powered", False), (data["q12"]["native"], "run_id", "local"),
        ]:
            with self.subTest(key=key, value=value):
                old = obj[key]
                obj[key] = value
                self.check()
                obj[key] = old
        self.check(args=[*self.args(), "--require-audit"])
        del data["checks"]["Analyze (rust)"]
        self.check()

    def test_failed_campaign_and_forged_budget(self):
        self.evidence["q12"]["native"] = q12(self.root, "native", self.native, miss=True)
        self.assertIn("Q12 failed", self.check()["error"])
        write(self.root / "native/series/budget.json", {"within_budget": True})
        self.assertIn("altered", self.check()["error"])

    def test_swapped_native_cli(self):
        self.evidence["q12"]["native"] = q12(self.root, "native", "a" * 64)
        self.check()

    def test_wrong_package_source_even_when_rehashed(self):
        self.evidence["crates"]["sha256"]["adler-core"] = crate(
            self.root / "crates" / f"adler-core-{VERSION}.crate", "adler-core", "b" * 40)
        self.check()
        self.evidence["crates"]["sha256"]["adler-core"] = crate(
            self.root / "crates" / f"adler-core-{VERSION}.crate", "adler-core", dirty=True)
        self.check()

    def test_corrupt_archive_and_missing_receipt(self):
        archive = next((self.root / "archives").glob("*.zip"))
        good = archive.read_bytes()
        archive.write_bytes(b"changed")
        self.check()
        archive.write_bytes(good)
        next((self.root / "archives").glob("*.json")).unlink()
        self.check()


if __name__ == "__main__":
    unittest.main()
