"""Round-trip synthetic history with two local Adler executables, without live lookups."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from audit_ephemeral import run_fixture
from audit_saved_reports import record, write


def inventory(directory):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(directory.iterdir())}


def audit(previous, candidate, root):
    env = dict(HOME=str(root), XDG_CACHE_HOME=str(root), XDG_CONFIG_HOME=str(root),
               PATH=os.defpath)
    if "SystemRoot" in os.environ:
        env["SystemRoot"] = os.environ["SystemRoot"]

    def run(binary, *args):
        return subprocess.run([binary, *args], cwd=root, env=env, check=True,
                              text=True, capture_output=True, timeout=30).stdout

    def report(binary, directory, key):
        return json.loads(run(binary, "--scans-dir", directory, "--report-scan", key,
                              "--report-format", "json"))

    versions = [run(b, "--version").splitlines()[0] for b in (previous, candidate)]
    modern = versions[0] == "adler 0.20.0"
    if not ((modern and versions[1].startswith(("adler 0.20.0", "adler 0.21.0")))
            or (versions[0] == "adler 0.19.0" and versions[1].startswith("adler 0.20.0"))):
        raise ValueError(versions)
    history = root / "originals"
    history.mkdir()
    for version in range(6):
        key = f"example{version}"
        data = record(key, 1700000000000 + version)
        data["extension"] = {"preserved": True}
        if version:
            data["schema_version"] = version
        else:
            del data["schema_version"], data["created_at_ms"]
        write(history, key, data)
    before = inventory(history)
    keys = [Path(name).stem for name in before]
    original = [report(previous, history, key) for key in keys]
    upgraded = [report(candidate, history, key) for key in keys]
    if modern:
        for reports, model in ((original, 2), (upgraded, 3)):
            if any(r["found_accounts"][0]["confidence"]["model_version"] != model for r in reports):
                raise RuntimeError("unexpected model in rollback pair")
    if before != inventory(history) or not all(r.get("revision") for r in upgraded):
        raise RuntimeError("upgrade changed originals or omitted a revision")
    if original != [report(previous, history, key) for key in keys] or before != inventory(history):
        raise RuntimeError("rollback changed saved files or previous reports")

    key = run_fixture(candidate, root, ephemeral=False)
    saved = root / "history"
    saved_before = inventory(saved)
    raw = json.loads((saved / f"{key}.json").read_bytes())
    if raw["schema_version"] != 5:
        raise RuntimeError("unexpected saved schema")
    for binary in (candidate, previous):
        summary = report(binary, saved, key)["summary"]
        if summary["total"] != 1 or summary["uncertain"] != 1:
            raise RuntimeError(f"saved outcome changed on read: {summary}")
    if saved_before != inventory(saved):
        raise RuntimeError("read changed new history")
    result = dict(versions=versions, original_sha256=before, unchanged=True,
                  new_schema=5, new_record_reopened=True)
    if modern:
        isolated = root / "unsupported"
        isolated.mkdir()
        test_id = run_fixture(candidate, isolated, ephemeral=False, constraint="[")
        folder = isolated / "history"
        before_retry = inventory(folder)
        for binary, expected in [(previous, {"other": "unsupported_constraint"}),
                                 (candidate, "unsupported_constraint")]:
            view = report(binary, folder, test_id)
            if (view["summary"]["uncertain"] != 1 or
                    view["uncertain_accounts"][0]["reason"] != expected):
                raise RuntimeError("rollback lost typed reason or issued a definite verdict")
        if before_retry != inventory(folder):
            raise RuntimeError("rollback modified typed outcome")
        result.update(typed_reason_round_trip=True, models=[2, 3])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(audit(args.previous.resolve(), args.candidate.resolve(),
                               Path(directory)), indent=2))
