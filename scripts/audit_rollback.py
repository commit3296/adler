"""Round-trip synthetic history with two local Adler executables, without live lookups."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from audit_ephemeral import isolated_env, run_fixture
from audit_saved_reports import record, write


def inventory(directory):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(directory.iterdir())}


def check_pair(versions):
    supported = {
        "adler 0.19.0": {"adler 0.20.0-rc.1", "adler 0.20.0"},
        "adler 0.21.0": {"adler 0.22.0-rc.1", "adler 0.22.0"},
        "adler 0.20.0": {"adler 0.21.0-rc.1", "adler 0.21.0"},
    }
    previous, candidate = versions
    if candidate not in supported.get(previous, set()):
        raise ValueError(f"unsupported rollback pair: {versions}")
    return previous != "adler 0.19.0"


def check_rejection(proc, reason):
    if proc.returncode <= 0 or proc.stdout or f"incomplete replay: {reason}" not in proc.stderr:
        raise RuntimeError(f"expected explicit replay rejection: {reason}")


def manifests(previous, candidate, history, root, execute, schemas, models):
    """Pin all eligible inputs. Only each originating reader may replay its manifest."""
    folder = root / "manifests"
    folder.mkdir()
    paths = [folder / f"report{schema}-model{model}.json"
             for schema, model in zip(schemas, models, strict=True)]
    args = ("--scans-dir", history, "--report-format", "json")
    target = "example5"
    expected = inventory(history)
    pinned = {}
    reports = []
    for binary, schema, model, path in zip((previous, candidate), schemas, models, paths, strict=True):
        report = execute(binary, *args, "--report-scan", target, "--report-manifest", path).stdout
        manifest = json.loads(path.read_bytes())
        if (manifest["version"] != 1
                or manifest["interpretation"] != f"saved_report_v{schema}_points_v{model}_timeline_v{model-1}"
                or manifest["target"]["id"] != target
                or manifest["target"]["revision"] != json.loads(report)["revision"]
                or manifest["excluded"]["undated"] != 1
                or [v["id"] for v in manifest["prior"]] != [f"example{i}" for i in range(1, 5)]):
            raise RuntimeError("unexpected manifest policy or source selection")
        for item in [manifest["target"], *manifest["prior"]]:
            if item["sha256"] != expected[item["id"] + ".json"]:
                raise RuntimeError("manifest input digest differs")
        normalized = json.dumps(json.loads(report), ensure_ascii=False, separators=(",", ":")).encode()
        if hashlib.sha256(normalized).hexdigest() != manifest["report_sha256"]:
            raise RuntimeError("manifest did not bind the emitted report")
        reports.append(report)
        pinned[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    if reports[0] == reports[1]:
        raise RuntimeError("two interpretation models unexpectedly produced identical reports")

    def replay(binary, index, reason=None, directory=history):
        result = execute(binary, "--scans-dir", directory, "--report-format", "json",
                         "--replay-manifest", paths[index], check=reason is None)
        if reason:
            check_rejection(result, reason)
        elif result.stdout != reports[index]:
            raise RuntimeError("exact replay disagrees with original report")

    incompatible = "unsupported manifest or interpretation"
    replay(candidate, 0, incompatible)
    replay(candidate, 1)
    replay(previous, 1, incompatible)
    replay(previous, 0)
    # Alter a disposable copy, leaving all originals untouched even on failure.
    changed = root / "changed"
    changed.mkdir()
    for p in history.iterdir():
        (changed / p.name).write_bytes(p.read_bytes())
    prior = changed / "example1.json"
    prior.write_bytes(prior.read_bytes() + b" ")
    for index, binary in enumerate((previous, candidate)):
        replay(binary, index, "changed input", changed)
    prior.unlink()
    for index, binary in enumerate((previous, candidate)):
        replay(binary, index, "missing or unreadable input", changed)
    if expected != inventory(history) or pinned != inventory(folder):
        raise RuntimeError("replay modified originals or private manifests")
    return dict(manifest_sha256=pinned, eligible_inputs=5, undated_excluded=1,
                exact_replays=2, incompatible_rejected=2, changed_rejected=2, missing_rejected=2)


def audit(previous, candidate, root):
    env = isolated_env(root)

    def execute(binary, *args, check=True):
        return subprocess.run([binary, *args], cwd=root, env=env, check=check,
                              text=True, capture_output=True, timeout=30)

    def run(binary, *args):
        return execute(binary, *args).stdout

    def report(binary, directory, key):
        return json.loads(run(binary, "--scans-dir", directory, "--report-scan", key,
                              "--report-format", "json"))

    versions = [run(b, "--version").splitlines()[0] for b in (previous, candidate)]
    modern = check_pair(versions)
    current = versions[0] == "adler 0.21.0"
    schemas = (5, 6) if current else (5, 5)
    models = (3, 3) if current else (2, 3)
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
        for reports, schema, model in zip((original, upgraded), schemas, models, strict=True):
            if any(r["schema_version"] != schema or r.get("undated", False) != (i == 0)
                   for i, r in enumerate(reports)):
                raise RuntimeError("report schema or undated status changed")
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
        result["replay"] = manifests(previous, candidate, history, root, execute, schemas, models)
        # Also test a native record written by the previous reader, rather
        # than relying solely on modeled schema versions.
        prior = root / "previous"
        prior.mkdir()
        prior_id = run_fixture(previous, prior, ephemeral=False)
        for directory, saved_id in [(prior / "history", prior_id), (saved, key)]:
            digests = inventory(directory)
            views = [report(binary, directory, saved_id) for binary in
                     (previous, candidate, previous)]
            if (views[0] != views[2] or inventory(directory) != digests
                    or any(v["summary"]["uncertain"] != 1 or v["summary"]["total"] != 1
                           or v["uncertain_accounts"][0]["reason"] != "username_not_allowed"
                           for v in views)):
                raise RuntimeError("fresh native write changed on upgrade or rollback")
        result["native_writes_preserved"] = 2
        isolated = root / "unsupported"
        isolated.mkdir()
        test_id = run_fixture(candidate, isolated, ephemeral=False, constraint="[")
        folder = isolated / "history"
        before_retry = inventory(folder)
        legacy_reason = "unsupported_constraint" if current else {"other": "unsupported_constraint"}
        for binary, expected in [(previous, legacy_reason),
                                 (candidate, "unsupported_constraint")]:
            view = report(binary, folder, test_id)
            if (view["summary"]["uncertain"] != 1 or
                    view["uncertain_accounts"][0]["reason"] != expected):
                raise RuntimeError("rollback lost typed reason or issued a definite verdict")
        if before_retry != inventory(folder):
            raise RuntimeError("rollback modified typed outcome")
        result.update(typed_reason_round_trip=True, models=list(models))
        if current:
            from audit22_cache import audit as cache_audit
            from audit_ephemeral import audit as ephemeral_audit
            prior_cache = cache_audit(previous)
            cache_audit(candidate, candidate=True)
            if cache_audit(previous) != prior_cache:
                raise RuntimeError("previous cache controls changed after rollback")
            for index, binary in enumerate((previous, candidate, previous)):
                home = root / f"ephemeral-{index}"
                home.mkdir()
                ephemeral_audit(binary, home)
            result.update(report_schemas=list(schemas), undated_preserved=True,
                          cache_control_rounds=3, ephemeral_rounds=3)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(audit(args.previous.resolve(), args.candidate.resolve(),
                               Path(directory)), indent=2))
