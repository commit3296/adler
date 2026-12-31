"""Rehearse the v0.22 to v0.23 transition using disposable history and loopback."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import audit23
from audit_ephemeral import isolated_env, run_fixture
from audit_parity import require
from audit_rollback import check_rejection, inventory

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE.parent / "docs/evidence/v0.23.0"


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_build(binary, expected, revision, versions):
    require(digest(binary) == expected, "unreviewed executable")
    require(re.fullmatch("[0-9a-f]{40}", revision), "expected full source revision")
    lines = subprocess.check_output([binary, "--version"], text=True, timeout=15).splitlines()
    require(lines[0] in versions and lines[1:] == [
        "commit:   " + revision[:12], "target:   aarch64-apple-darwin", "features: impersonate",
    ], "unexpected build provenance")
    return dict(sha256=expected, version=lines[0], source_base=revision)


def snapshot_restore(stable, candidate, home, *, same_interpretation=False):
    """Quarantine post-upgrade writes and restore a separate stable copy."""
    original = home / "original"
    original.mkdir()
    audit23.fixtures(original)
    snapshot = home / "snapshot"
    shutil.copytree(original, snapshot)
    expected = inventory(original)
    env = isolated_env(home)

    def execute(binary, history, *args, check=True):
        return subprocess.run([binary, "--scans-dir", history, "--report-format", "json", *args],
                              env=env, cwd=home, timeout=30, capture_output=True, text=True, check=check)

    manifest = home / "stable.json"
    before = execute(stable, original, "--report-scan", "rollback", "--report-manifest", manifest).stdout
    pinned = digest(manifest)
    interpretation = audit23.NEW if same_interpretation else audit23.OLD
    require(load(manifest)["interpretation"] == interpretation, "stable replay interpretation")
    working = home / "working"
    shutil.copytree(snapshot, working)
    upgraded = execute(candidate, working, "--report-scan", "rollback").stdout
    if same_interpretation:
        replay = execute(candidate, working, "--replay-manifest", manifest)
        require(replay.stdout == upgraded == before, "upgraded manifest replay")
        require(inventory(working) == expected, "upgraded reader modified history")
    else:
        require(upgraded != before, "missing revision-boundary change")
    prior = working / "rollbackfirst.json"
    prior.write_bytes(prior.read_bytes() + b" ")
    for reason in ("changed input", "missing or unreadable input"):
        for reader in ((stable, candidate) if same_interpretation else (stable,)):
            proc = execute(reader, working, "--replay-manifest", manifest, check=False)
            check_rejection(proc, reason)
        prior.unlink(missing_ok=True)

    # Never restore over a directory containing writes from the newer executable.
    working.rename(home / "quarantine")
    shutil.copytree(snapshot, working)
    restored = execute(stable, working, "--replay-manifest", manifest).stdout
    report = execute(stable, working, "--report-scan", "rollback").stdout
    require(restored == before == report and digest(manifest) == pinned, "stable exact restore")
    require(all(inventory(p) == expected for p in (working, original, snapshot)), "snapshot drift")

    for label, writer in (("stable", stable), ("candidate", candidate)):
        root = home / label
        root.mkdir()
        key = run_fixture(writer, root, ephemeral=False)
        directory = root / "history"
        files = inventory(directory)
        require(load(directory / (key + ".json"))["schema_version"] == 5, "native history version")
        views = [json.loads(execute(b, directory, "--report-scan", key).stdout)
                 for b in (stable, candidate, stable)]
        require(views[0] == views[2] and all(
            v["schema_version"] == 6 and v["summary"]["total"] == v["summary"]["uncertain"] == 1
            and v["uncertain_accounts"][0]["reason"] == "username_not_allowed" for v in views
        ) and inventory(directory) == files, "native history round trip")
    return dict(files_restored=len(expected), changed_rejected=True, missing_rejected=True,
                stable_export_exact=True, native_writes_preserved=2, saved_schema=5, report_schema=6)


def verify_docs(docs):
    preview = load(EVIDENCE / "v0.23.0-preview.json")
    expected = preview["fallback"]
    folder = docs / "dist/quality"
    path = folder / "v0.22.0.json"
    require(expected["tag"] == "v0.22.0" and digest(path) == expected["sha256"]
            and path.read_bytes() == (docs / "public/quality" / path.name).read_bytes()
            and not (folder / "v0.23.0-preview.json").exists(), "stable documentation fallback")
    return expected["sha256"]


def audit(stable, candidate, docs, candidate_sha256=None, revision=None):
    plan = load(EVIDENCE / "stage09/registration.json")
    builds = plan["builds"]
    base = plan["design"]["source"]
    if (candidate_sha256 is None) != (revision is None):
        raise ValueError("provide both candidate hash and source revision")
    preview = candidate_sha256 is None
    versions = ("adler 0.22.0",) if preview else ("adler 0.23.0-rc.1", "adler 0.23.0")
    old = verify_build(stable, builds["stable_sha256"], base, ("adler 0.22.0",))
    new = verify_build(candidate, builds["candidate_sha256"] if preview else candidate_sha256,
                       base if preview else revision, versions)
    fallback = verify_docs(docs)

    def probe(name, *args):
        raw = subprocess.check_output([sys.executable, "-B", HERE / name, *args], timeout=300)
        return json.loads(raw)

    with tempfile.TemporaryDirectory() as tmp:
        restored = snapshot_restore(stable, candidate, Path(tmp))
    for script, flags in (("audit_history_compat.py", ["--check"]), ("audit_ephemeral.py", [])):
        for binary in (stable, candidate):
            probe(script, binary, *flags)
    clients = probe("audit23.py", candidate, "--previous", stable)
    coverage = probe("audit_scope23.py", candidate)
    for actual, source in ((clients, "stage03/rollback.json"), (coverage, "stage07/parity.json")):
        require(json.dumps(actual, sort_keys=True) == json.dumps(load(EVIDENCE / source), sort_keys=True),
                "client parity drift")
    require(digest(stable) == old["sha256"] and digest(candidate) == new["sha256"], "executable changed")
    return dict(schema_version=1, stage10_preview=preview, stable=old, candidate=new,
                docs_fallback_sha256=fallback, restoration=restored, history_compat_builds=2,
                ephemeral_builds=2, history=clients, coverage=coverage)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stable", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--docs", type=Path, required=True)
    parser.add_argument("--candidate-sha256")
    parser.add_argument("--revision")
    args = parser.parse_args()
    result = audit(args.stable.resolve(), args.candidate.resolve(), args.docs.resolve(),
                   args.candidate_sha256, args.revision)
    print(json.dumps(result, sort_keys=True, indent=2))
