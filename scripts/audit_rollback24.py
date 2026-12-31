"""Exercise a pinned v0.23.0 to v0.24.0 transition with disposable installs and history."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib

from audit_ephemeral import isolated_env
from audit_parity import require
from audit_retention24 import rehearsal
from audit_rollback23 import digest, load, snapshot_restore
from release_archive import binary_bytes, metadata, unique_fields
from verify_release_set import TARGETS, transition24, verify_archive

ROOT = Path(__file__).resolve().parents[1]
PREVIOUS = "2bdbde996d2985d7cca644c2527fc4426c536b82"
FALLBACK = "e06aa38a594cf18926fb7a2a4368b5385c6aaac68677fdbeddb84a36cbe3d996"


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False)


def verify_docs(docs):
    expected = load(ROOT / "docs/evidence/v0.24.0/v0.24.0-preview.json")["fallback"]
    require(expected == dict(tag="v0.23.0", schema_version=3, sha256=FALLBACK), "preview fallback")
    for tree in ("dist", "public"):
        root = docs / tree
        require(digest(root / "quality/v0.23.0.json") == FALLBACK, "stable download")
        for path in ("integrate", "quality-preview-024", "quality/v0.24.0-preview.json"):
            require(not (root / path).exists(), "unapproved draft in stable tree")


def install(archive, folder, expected_banner, expected_digest):
    require(digest(archive) == expected_digest, "unreviewed archive")
    folder.mkdir()
    exe = folder / ("adler.exe" if archive.suffix == ".zip" else "adler")
    exe.write_bytes(binary_bytes(archive))
    exe.chmod(0o755)
    actual = subprocess.check_output([exe, "--version"], cwd=folder, env=isolated_env(folder),
                                     timeout=30).decode("utf-8").splitlines()
    require(actual == expected_banner, "unpacked executable identity")
    return exe


def check_clients(candidate, home):
    examples = ROOT / "examples/integration"
    env = isolated_env(home)
    env["ADLER_BIN"] = str(candidate)

    def run(script, *args):
        result = subprocess.check_output([sys.executable, "-B", examples / script, *args],
                                         cwd=home, env=env, timeout=120)
        return json.loads(result, object_pairs_hook=unique_fields)

    cli = run("cli.py")
    http = run("http_preview.py", candidate, "--include-base")
    mcp = run("mcp.py", candidate)
    expected = load(ROOT / "docs/evidence/v0.24.0/stage07/routes.json")
    require(canonical(cli) == canonical(http["base"]) == canonical(mcp["base"])
            == canonical(expected["base"]), "base client previews")
    for response in (http, mcp):
        require(canonical(response["execution"]) == canonical(expected["execution"])
                and response["previews"] == 6 and response["rejected"] == 3, "client results")
    require(mcp["transports"] == ["stdio", "http"], "MCP transports")


def check_history(stable, candidate, root):
    snapshot = root / "snapshot"
    snapshot.mkdir()
    restored = snapshot_restore(stable, candidate, snapshot, same_interpretation=True)
    require(restored["files_restored"] == 13 and restored["native_writes_preserved"] == 2,
            "manifest and writer coverage")
    capacity = root / "capacity"
    capacity.mkdir()
    require(rehearsal(capacity, stable, candidate) ==
            load(ROOT / "docs/evidence/v0.24.0/stage02/retention.json"), "retention drift")
    check_clients(candidate, root)


def audit(stable_archive, candidate_archive, receipt, target, commit, version):
    expected = transition24(version, target)
    require(expected and commit != PREVIOUS, "expected a new v0.24.0 revision")
    features = "impersonate" if TARGETS[target] == "impersonate" else ""
    require(stable_archive.name == candidate_archive.name and not stable_archive.is_symlink(),
            "stable archive target")
    require(receipt.is_file() and not receipt.is_symlink(), "native receipt")
    record = json.loads(receipt.read_bytes(), object_pairs_hook=unique_fields)
    require(isinstance(record, dict), "receipt format")
    # A local operator may recheck an already verified receipt. Never accept a stale result.
    repeat = "upgrade" in record
    if repeat:
        require(canonical(record.pop("upgrade")) == canonical(expected), "stale upgrade receipt")
    verify_archive(candidate_archive, record, target, commit, version, require_upgrade=False)
    if repeat:
        # A failed rerun must not leave a prior success eligible for reconciliation.
        receipt.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        stable = install(stable_archive, root / "stable", metadata(target, "0.23.0", PREVIOUS, features),
                         expected["previous_archive_sha256"])
        candidate = install(candidate_archive, root / "candidate", metadata(target, version, commit, features),
                            record["sha256"])
        previous_digest = digest(stable)
        check_history(stable, candidate, root)
        require(digest(stable) == previous_digest and digest(candidate) == record["binary_sha256"],
                "installed executable changed")
    record["upgrade"] = expected
    verify_archive(candidate_archive, record, target, commit, version)
    receipt.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return expected


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stable_archive", type=Path)
    parser.add_argument("candidate_archive", type=Path)
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--target", required=True, choices=TARGETS)
    parser.add_argument("--docs", type=Path)
    args = parser.parse_args()
    if args.docs:
        verify_docs(args.docs)
    version = tomllib.loads((ROOT / "Cargo.toml").read_text(encoding="utf-8"))["workspace"]["package"]["version"]
    print(json.dumps(audit(args.stable_archive, args.candidate_archive, args.receipt,
                           args.target, args.commit, version), sort_keys=True))
