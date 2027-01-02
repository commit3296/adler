"""Measure order sensitivity at 200 files. Diagnostic only, never a Q12 verdict."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

from budget08 import require
from history08 import checkpoint
import measure
import paired24 as paired
import save08
import save24
import telemetry24


def schedule():
    # Adjacent blocks reverse every launch. Rotate which comparison goes first.
    for n in range(1, 4):
        for production in (False, True):
            for mode in ("cold", "warm"):
                control_first = (n % 2 == 0) != production
                for control in (control_first, not control_first):
                    for reverse in (False, True):
                        yield dict(round=n, production=production, mode=mode,
                                   same_build=control, reverse=reverse)


def verify_servers(pin, paths):
    require(measure.machine() == pin["machine"], "changed host")
    for arm, path in paths.items():
        require(save08.build_info(path) == pin["builds"][arm], "changed binary or profile")
        require(paired.server_identity(path) == pin["server_identity"][arm], "changed server identity")


def check_pair(spec, runs):
    require([r["binary"] for r in runs] == list(paired.ARMS), "wrong pair")
    for index, run in enumerate(runs):
        require(run["round"] == spec["round"] and run["mode"] == spec["mode"]
                and run["files"] == 200 and run["failure"] is None, "failed or substituted pair")
        paired.check_rows(run["samples"])
        for s in run["samples"]:
            offset = s["run"] - 1 if spec["mode"] == "cold" else 0
            swapped = ((offset + spec["round"]) % 2 == 0) != spec["reverse"]
            require(s["arm_order"] == (index ^ swapped), "wrong order")
            require(s["result_sha256"] == paired.REVISIONS["200"], "wrong saved revision")
            require(all(type(s[k]) is int and s[k] > 0 for k in ("save_ns", "prune_ns", "direct_ns"))
                    and s["monotonic_end_ns"] - s["monotonic_start_ns"] >=
                    s["save_ns"] + s["prune_ns"] + s["direct_ns"], "invalid timing")


def contrasts(forward, reverse, operation):
    def value(s):
        return s["direct_ns"] if operation == "direct" else s["save_ns"] + s["prune_ns"]

    n = forward[0]["round"]

    def compare(groups):
        return paired.compare(n, operation, dict(zip(paired.ARMS, groups, strict=True)))

    result = {}
    for name, runs in (("forward", forward), ("reverse", reverse)):
        result[name] = compare([[value(s) for s in run["samples"]] for run in runs])
    # Each arm occupies each position once per observed index across the two blocks.
    by_position = {}
    for position, label in enumerate(("first", "second")):
        by_position[label] = [
            [value(a if a["arm_order"] == position else b)
             for a, b in zip(f["samples"], r["samples"], strict=True)]
            for f, r in zip(forward, reverse, strict=True)
        ]
        result[label] = compare(by_position[label])
    # Here the baseline slot represents launching first, candidate means second.
    for i, arm in enumerate(paired.ARMS):
        result[arm + "_second_vs_first"] = compare([by_position["first"][i], by_position["second"][i]])
    return result


def binding(pin):
    paired.validate(pin)
    return dict(diagnostic=True, manifest_sha256=paired.digest(pin), harness_sha256=paired.sha(Path(__file__)),
                telemetry_sha256=paired.sha(Path(telemetry24.__file__)))


def summarize(root, pin):
    identity = binding(pin)
    require(paired.read(root / "before.json") == paired.read(root / "after.json") == identity,
            "diagnostic identity mismatch")
    report = dict(**identity, receipts=[], pairs=[])
    for i, spec in enumerate(schedule()):
        block = paired.read(root / f"pair-{i:02}.json")
        require(block["binding"] == identity and block["spec"] == spec and block["complete"] is True,
                "incomplete or substituted diagnostic")
        runs = block["runs"]
        check_pair(spec, runs)
        report["receipts"].append(paired.digest(block))
        if not spec["reverse"]:
            forward = runs
        else:
            report["pairs"].append(dict(round=spec["round"], mode=spec["mode"],
                                        production=spec["production"], same_build=spec["same_build"],
                                        direct=contrasts(forward, runs, "direct"),
                                        save_prune=contrasts(forward, runs, "save_prune")))
    return report


def collect(root, pin, paths):
    identity = binding(pin)
    verify_servers(pin, paths)
    checkpoint(root / "before.json", identity)
    args = SimpleNamespace(samples=41, warmup=3, timeout=15)
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "fixture"
        require(measure.write_fixture(source, 200) == paired.FIXTURE, "wrong fixture")
        for i, spec in enumerate(schedule()):
            binaries = dict(paths)
            if spec["same_build"]:
                binaries["baseline"] = paths["candidate"]
            path = root / f"pair-{i:02}.json"

            def partial(runs):
                checkpoint(path, dict(binding=identity, spec=spec, runs=runs, complete=False))

            runs = save24.run_pair(binaries, source, spec["round"], spec["mode"], 200, args,
                                   production=spec["production"], reverse=spec["reverse"], progress=partial)
            partial(runs)
            check_pair(spec, runs)
            checkpoint(path, dict(binding=identity, spec=spec, runs=runs, complete=True))
        require(measure.fingerprint(source) == {k: paired.FIXTURE[k] for k in ("fixture_sha256", "fixture_bytes")},
                "modified fixture")
    verify_servers(pin, paths)
    checkpoint(root / "after.json", binding(pin))
    checkpoint(root / "diagnostic.json", summarize(root, pin))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("record", "collect", "replay"):
        cmd = commands.add_parser(action)
        cmd.add_argument("manifest", type=Path)
        cmd.add_argument("output", type=Path)
        if action != "replay":
            for arm in paired.ARMS:
                cmd.add_argument(arm, type=Path)
    args = parser.parse_args()
    root = args.output
    if args.action == "record":
        if sys.platform != "darwin":
            parser.error("macOS iostat required")
        root.mkdir()
        return telemetry24.collect(root / "host.jsonl", "disk0",
                                   [sys.executable, "-B", Path(__file__), "collect", *sys.argv[2:]])
    pin = paired.read(args.manifest)
    if args.action == "collect":
        require(not any(root.glob("*.json")), "existing diagnostic")
        collect(root, pin, {arm: getattr(args, arm).resolve() for arm in paired.ARMS})
    else:
        report = summarize(root, pin)
        require(paired.digest(report) == paired.digest(paired.read(root / "diagnostic.json")), "altered diagnostic")
        print(json.dumps(dict(diagnostic=True, digest=paired.digest(report), pairs=len(report["pairs"]))))


if __name__ == "__main__":
    sys.exit(main())
