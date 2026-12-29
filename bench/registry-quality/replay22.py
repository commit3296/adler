"""Run the stage 10 offline comparison. Only the explicit first run consumes the freeze."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import freeze22
import historical22
import holdout22
import lab06
import lab08
import probe06
import projection07
from compare import ROOT, unique_keys, finite_float
from fixtures08 import HERE, digest, encode
from merge_audit import read_json
from snapshot import digest as file_digest

BASE = "9c74fe829fe28e458b1ece1ad9bcd42f5d514952"
BRIDGE = Path("adler-core/src/observations08.rs")


def prepare(root, binary):
    ref = subprocess.check_output(["git", "rev-parse", "refs/tags/v0.21.0^{commit}"],
                                  cwd=ROOT, text=True).strip()
    if ref != BASE or file_digest(binary) != read_json(HERE / "stage01/baseline.json")["binary_sha256"]:
        raise ValueError("unexpected release source or binary")
    with tempfile.TemporaryFile() as archive:
        subprocess.run(["git", "archive", BASE], cwd=ROOT, check=True, stdout=archive)
        archive.seek(0)
        subprocess.run(["tar", "-xf", "-"], cwd=root, check=True, stdin=archive)
    shutil.copyfile(ROOT / BRIDGE, root / BRIDGE)
    with (root / BRIDGE.with_name("lib.rs")).open("a", encoding="utf-8") as stream:
        stream.write("\n#[cfg(test)]\nmod observations08;\n")
    subprocess.run(["cargo", "build", "--locked", "--offline", "-p", "adler-cli"],
                   cwd=ROOT, check=True, stdout=sys.stderr)


def release_controls(root, batch):
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "controls.json").write_text(encode(batch), encoding="utf-8")
        subprocess.run(["cargo", "test", "--offline", "--locked", "-p", "adler-core",
                        "--lib", "--", "--ignored", "--exact", "observations08::observe"],
                       cwd=root, stdout=sys.stderr, check=True, timeout=600,
                       env=dict(os.environ, CARGO_TARGET_DIR=str(ROOT / "target"), ADLER_LAB08=tmp))
        return lab08.join(batch, read_json(Path(tmp) / "controls.out"))


def release_reports(binary, batch):
    # One source per invocation. Keep the raw release revision for the candidate join.
    replies = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        history = root / "history"
        history.mkdir()
        source = history / "case.json"
        env = dict(HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp, PATH=os.defpath)
        for item in batch:
            payload = item["payload"].encode()
            source.write_bytes(payload)
            raw = subprocess.check_output([binary, "--scans-dir", history, "--report-scan",
                                           "case", "--report-format", "json"], cwd=root, env=env,
                                          timeout=20, stdin=subprocess.DEVNULL)
            if list(history.iterdir()) != [source] or source.is_symlink() or source.read_bytes() != payload:
                raise ValueError("release changed saved source")
            report = json.loads(raw, object_pairs_hook=unique_keys, parse_constant=finite_float,
                                parse_float=finite_float)
            replies.append(dict(id=item["id"], sha256=digest(item["payload"]), report=report))
    return lab08.join(batch, replies)


def requests(rows):
    result = []
    for row in rows:
        payload = encode(row["fixture"])
        if digest(payload) != row["fixture_sha256"]:
            raise ValueError("unbound fixture")
        result.append(dict(id=row["id"], payload=payload))
    return result


def pair(row, before, after, state="returned"):
    return dict(id=row["id"], parent=row.get("source_group", row.get("parent")),
                split=row["split"], family=row["family"], reference=row["reference"],
                expected=row["expected"], baseline=dict(state=state, outcome=before),
                candidate=dict(state=state, outcome=after))


def verdict(observation):
    if "mixed_counts" in observation:
        return "mixed"
    return None if observation["outcome"] == "missing" else observation["outcome"]


def saved_pair(row, original, current):
    old = probe06._decision(original["report"], row["fixture"])
    revision = original["report"]["revision"]
    new = candidate_saved(row, current, revision)
    return dict(pair(row, verdict(old), new), release_revision=revision)


def candidate_saved(row, current, revision):
    fixture = row["fixture"]
    new = projection07.project(current["report"], fixture)
    # Check the source binding even for empty projections.
    lab08.saved(dict(row, expected=new["outcome"]), current,
                {row["fixture_sha256"]: revision})
    if "expected_issue" in row:
        issue = row["expected_issue"]
        n = len(fixture["outcomes"])
        audit = dict(source_rows=n, definite_sites=int(verdict(new) in ("found", "not_found")),
                     issues=[dict(kind=issue, offsets=list(range(n)))]) if issue else None
        reason = new["reason"] if verdict(new) is not None else None
        if current["report"].get("integrity") != audit or reason != row["expected_reason"]:
            raise ValueError(f"incorrect integrity or reason for {row['variant']}")
    return verdict(new)


def drop_reply(row, replies, index):
    fault = row["fixture"]
    key = fault["drop_reply_for"]
    reply = replies[key]
    if reply["sha256"] != fault["source_sha256"]:
        raise ValueError("wrong fault target")
    request = [index[key]]
    lab08.join(request, [reply])
    lab08.reject(lab08.join, request, [])


def fault_pair(row, original, current, index):
    drop_reply(row, original, index)
    drop_reply(row, current, index)
    return pair(row, None, None, "missing")


def collect(root, binary, first):
    if first != (holdout22.check()["status"] == "frozen_unscored"):
        raise ValueError("first-use flag inconsistent with receipt")
    prepare(root, binary)
    result = historical22.collect(root, binary)
    fresh = holdout22.begin_first_use() if first else freeze22.build()[1]
    if holdout22.check()["status"] != "regression_only":
        raise ValueError("missing first-use receipt")
    groups = {**lab06.datasets(), **fresh}
    controls = requests(groups["response_controls"] + groups["primary"])
    saved = requests(groups["saved_projections"] + groups["saved"])
    old = release_controls(root, controls)
    previous = release_reports(binary, saved)
    left, right = lab08.run(controls, saved)
    new, current = lab08.join(controls, left), lab08.join(saved, right)
    for name in ("response_controls", "primary"):
        result[name] = [pair(r, old[r["id"]]["outcome"], new[r["id"]]["outcome"])
                        for r in groups[name]]
    for name in ("saved_projections", "saved"):
        result[name] = [saved_pair(r, previous[r["id"]], current[r["id"]]) for r in groups[name]]
    index = {r["id"]: r for r in saved}
    result["accounting"] = [fault_pair(r, previous, current, index) for r in groups["accounting"]]
    return result


def render(results):
    sections = []
    for name, rows in sorted(results.items()):
        body = ",\n    ".join(map(encode, rows))
        sections.append(f'  "{name}": [\n    {body}\n  ]')
    return "{\n" + ",\n".join(sections) + "\n}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--first-use", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        results = collect(Path(directory), args.binary.resolve(), args.first_use)
        print(render(results))
