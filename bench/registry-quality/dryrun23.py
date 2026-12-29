"""Rehearse the two offline boundaries. No panel inputs or reference labels enter the builds."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

import controls23
import lab06
import lab08
import panel23
import projection07
import replay22
from compare import ROOT
from fixtures08 import digest, encode
from merge_audit import read_json
from snapshot import digest as file_digest

OUT = panel23.OUT.parent / "stage10"
PINS = OUT / "builds.json"
REHEARSAL = OUT / "rehearsal.json"
SIDES = ("stable", "candidate")


def freeze(artifacts):
    builds = read_json(panel23.PLAN)["builds"]
    pins = {key: file_digest(path) for key, path in artifacts.items()}
    if any(pins[side] != builds[side + "_sha256"] for side in SIDES):
        raise ValueError("wrong CLI build")
    if len(set(pins.values())) != 4 or file_digest(ROOT / replay22.BRIDGE) != builds["adapter_sha256"]:
        raise ValueError("unverified test executables or bridge")
    return dict(schema_version=1, executables=pins, registration_sha256=file_digest(panel23.PLAN),
                adapter_sha256=builds["adapter_sha256"], tools=tools())


def tools():
    return {name: file_digest(Path(__file__).with_name(name)) for name in
            ("dryrun23.py", "projection07.py", "probe06.py", "lab08.py", "replay22.py")}


def decoded(executable, rows):
    batch = replay22.requests(rows)
    owners = {}
    for item in batch:
        token = secrets.token_hex(32)
        owners[token] = item["id"]
        item["id"] = token
    secrets.SystemRandom().shuffle(batch)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / "controls.json").write_bytes(encode(batch).encode())
        subprocess.run([executable.resolve(), "--ignored", "--exact", "observations08::observe"],
                       env=dict(PATH=os.defpath, HOME=tmp, ADLER_LAB08=tmp), cwd=tmp,
                       stdout=subprocess.DEVNULL, check=True, timeout=120)
        replies = lab08.join(batch, read_json(path / "controls.out"))
    return {owners[token]: reply["outcome"] for token, reply in replies.items()}


def summarize(rows, before, after):
    expected = {r["id"]: r["expected"] for r in rows}
    if not rows or len(rows) != len(expected) or before.keys() != expected.keys() or after.keys() != expected.keys():
        raise ValueError("incomplete rehearsal")
    return dict(cases=len(rows), input_sha256=digest(encode({r["id"]: r["fixture_sha256"] for r in rows})),
                expected=dict(Counter(expected.values())), changed=sum(before[k] != after[k] for k in expected),
                stable_matches=sum(before[k] == v for k, v in expected.items()),
                candidate_matches=sum(after[k] == v for k, v in expected.items()),
                stable_sha256=digest(encode(before)), candidate_sha256=digest(encode(after)))


def rehearsal(artifacts=None):
    pins = read_json(PINS)
    builds = read_json(panel23.PLAN)["builds"]
    if (pins["tools"] != tools() or pins["registration_sha256"] != file_digest(panel23.PLAN)
            or pins["adapter_sha256"] != builds["adapter_sha256"]
            or any(pins["executables"][s] != builds[s + "_sha256"] for s in SIDES)):
        raise ValueError("stale artifact pins")
    controls = controls23.rows()
    saved = lab06.datasets()["saved_projections"]
    if artifacts is None:
        # CI reconstructs the expected tie. Only an explicit four-artifact run measures it.
        answers = [{r["id"]: r["expected"] for r in controls}] * 2
        projections = [{r["id"]: r["expected"] for r in saved}] * 2
    else:
        panel23.verify(PINS, freeze(artifacts))
        answers = [decoded(artifacts[s + "_core"], controls) for s in SIDES]
        projections = [{r["id"]: r["outcome"] for r in projection07.observe(artifacts[s], saved)}
                       for s in SIDES]
        panel23.verify(PINS, freeze(artifacts))
    return dict(schema_version=1, builds_sha256=file_digest(PINS), independent_support=0,
                usage="regression_only", decoded_response=summarize(controls, *answers),
                saved_projection=summarize(saved, *projections),
                skipped=["live_transport", "browser", "availability", "independent_panel"],
                saved_also_skips=["response_decoding", "signal_evaluation", "aggregation"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", action="store_true", help="print artifact pins before execution")
    for name in ("stable", "candidate", "stable-core", "candidate-core"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = vars(parser.parse_args())
    result = freeze(args) if args.pop("freeze") else rehearsal(args)
    print(panel23.render(result), end="")
