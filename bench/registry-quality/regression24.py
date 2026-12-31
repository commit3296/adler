"""Run fictional controls on two local builds. No network or independent evidence."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import subprocess

import controls23
import dryrun23
import historical22
import lab06
import policy23
import projection07
import replay23
import snapshot
from integration24 import BINARY


def grouped(inputs, rows, ordered):
    groups = defaultdict(list)
    for row in rows:
        votes = inputs[row["id"]]
        groups[tuple(votes if ordered else sorted(votes))].append(row)
    conflicts = []
    matches = 0
    for members in groups.values():
        outcomes = {m["candidate"]["outcome"] for m in members}
        if len(outcomes) != 1:
            raise ValueError("inconsistent decision under permutation")
        if len({m["reference"] for m in members}) > 1:
            conflicts.append(sorted(m["id"] for m in members))
        else:
            matches += int(outcomes == {members[0]["expected"]})
    return dict(groups=len(groups), conflicts=sorted(conflicts),
                scored=len(groups)-len(conflicts), matched=matches)


def history(executable):
    raw = subprocess.check_output([executable, "synthetic_quality::synthetic_vote_report",
                                   "--exact", "--nocapture"], text=True, timeout=60)
    contract = historical22.vote_contract()
    rows = historical22.vote_rows(contract, (contract["synthetic"], contract["cases"]),
                                  snapshot.parse_report(raw))
    result = policy23.evaluate(rows)
    if result["violations"] or result["changes"]:
        raise ValueError("historical decisions need review")
    inputs = policy23._frozen()[0]["inputs"]
    return dict(ordered=grouped(inputs, rows, True), multiset=grouped(inputs, rows, False))


def run(paths):
    replay23.preflight()
    pins = {k: snapshot.digest(p) for k, p in paths.items()}
    if pins["stable"] != BINARY or len(set(pins.values())) != len(paths):
        raise ValueError("wrong release or repeated executable")
    sides = ("stable", "candidate")
    controls = controls23.rows()
    saved = lab06.datasets()["saved_projections"]
    votes = [history(paths[s+"_core"]) for s in sides]
    if votes[0] != votes[1]:
        raise ValueError("historical grouping changed")
    responses = [dryrun23.decoded(paths[s+"_core"], controls) for s in sides]
    projections = [{r["id"]: r["outcome"] for r in projection07.observe(paths[s], saved)}
                   for s in sides]
    results = dict(decoded=dryrun23.summarize(controls, *responses),
                   saved=dryrun23.summarize(saved, *projections))
    for name, n in (("decoded", 144), ("saved", 220)):
        result = results[name]
        if result["changed"] or any(result[k] != n for k in ("cases", "stable_matches", "candidate_matches")):
            raise ValueError(f"failed {name} comparison")
    if pins != {k: snapshot.digest(p) for k, p in paths.items()}:
        raise ValueError("executable changed during replay")
    return dict(executables=pins, historical=votes[0], independent_support=0,
                usage="offline_regression_only", **results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("stable", "stable-core", "candidate", "candidate-core"):
        parser.add_argument("--"+key, type=Path, required=True)
    print(json.dumps(run(vars(parser.parse_args())), indent=2, sort_keys=True))
