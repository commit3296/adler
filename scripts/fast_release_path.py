"""Calculate Fast Release critical paths. Durations are seconds, including queues."""
import argparse
import json
from math import isfinite
from pathlib import Path

from fast_release_timeline import require
from verify_release_set import TARGETS


def longest(graph):
    """Each node has a duration and direct dependencies. Resolve joins once."""
    done = {}
    pending = dict(graph)
    while pending:
        ready = [key for key, (_, deps) in pending.items() if set(deps) <= done.keys()]
        require(ready, "cyclic or missing dependencies")
        for key in ready:
            duration, deps = pending.pop(key)
            require(type(duration) in (int, float) and isfinite(duration) and duration >= 0,
                    "invalid duration for " + key)
            start, path = max((done[d] for d in deps), default=(0, []))
            done[key] = (start + duration, [*path, key])
    return done


def estimate(seconds, *, early_local=False):
    deps = {key: [] for key in (*TARGETS, "server_pair", "ci", "security", "packages", "docs_preview")}
    deps.update(
        reconcile=list(TARGETS),
        q12_setup=["aarch64-apple-darwin", "server_pair"],
        q12_local=["q12_setup"],
        q12_native=["q12_local"],
        approval=["ci", "security", "reconcile", "q12_native", "packages", "docs_preview"],
        publish=["approval"],
        sign_verify=["publish"],
        registry_readback=["publish"],
        install=["sign_verify", "registry_readback"],
        docs_public=["install"],
    )
    if early_local:
        # server_pair and local_cli are readiness times from the same origin.
        # Wait for the local series to finish before touching the Mac again.
        deps.update(local_cli=[], q12_setup=["server_pair", "local_cli"],
                    native_setup=["aarch64-apple-darwin", "q12_local"],
                    q12_native=["native_setup"])
    require(set(seconds) == set(deps), "unexpected or missing phases")
    result = longest({name: (seconds[name], needs) for name, needs in deps.items()})
    total, path = result["docs_public"]
    return dict(schema=1, kind="scenario_only", seconds=total, critical_path=path,
                over_budget_seconds=max(total - 300, 0), finish={k: v[0] for k, v in result.items()})


def lower_bounds(snapshot, observations):
    """Independent constraints, never splice different release clocks together."""
    durations = {}
    for r in snapshot["rc"]:
        rev = r["id"].split("-")[-1]
        if observations["sha"].startswith(rev):
            require(r["id"] in (f"rc1-local-{rev}", f"rc1-native-{rev}"), "unknown campaign")
            require(r["id"] not in durations and r["end_ns"] > r["start_ns"], "invalid interval")
            durations[r["id"]] = (r["end_ns"] - r["start_ns"]) / 1e9
    require(len(durations) == 2, "need both archived campaigns")
    constraints = {"sequential_campaigns": sum(durations.values())}
    for run in observations["runs"]:
        require(run["head_sha"] == observations["sha"], "mixed revisions")
        require([a["run_attempt"] for a in run["attempts"]] == list(range(1, run["run_attempt"] + 1)),
                "missing attempt")
        constraints[str(run["id"])] = run["seconds"]
    return dict(schema=1, kind="independent_observations", sha=observations["sha"],
                segments=constraints, over_300={k: v - 300 for k, v in constraints.items() if v > 300})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rc-observations", action="store_true")
    mode.add_argument("--early-local", action="store_true",
                      help="model local Q12 before native delivery, with explicit local_cli and native_setup")
    args = parser.parse_args()
    data = json.loads(args.input.read_bytes())
    if args.rc_observations:
        from fast_release_timeline import SNAPSHOT
        result = lower_bounds(json.loads(SNAPSHOT.read_bytes()), data)
    else:
        result = estimate(data, early_local=args.early_local)
    print(json.dumps(result, indent=2, allow_nan=False))
