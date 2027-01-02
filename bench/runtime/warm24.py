"""Replicate warm direct reads in independent processes. No Q12 verdict."""
import argparse
import json
from pathlib import Path
from statistics import median
import sys
import tempfile
from types import SimpleNamespace

import balance24
from budget08 import require, stats
from history08 import checkpoint
import measure
import paired24 as paired
import save24
import telemetry24


def drift(samples):
    """Partition recorded observations without dropping the center observation."""
    values = [row["direct_ns"] for row in samples]
    require(len(values) == 41, "wrong drift window")
    first, middle, last = map(median, (values[:10], values[10:-10], values[-10:]))
    return dict(first10_ns=first, middle21_ns=middle, last10_ns=last,
                change_percent=round(100 * (last - first) / first, 4))


def schedule():
    # Each half contains two launches per position per arm and the same
    # average launch index for both arms. Match positions across the halves.
    for spec in balance24.schedule():
        if spec["mode"] == "warm" and not spec["reverse"]:
            for i, reverse in enumerate((False, True, True, False) * 2):
                yield dict(spec, reverse=reverse, replicate=i + 1)


def identity(pin):
    return dict(balance24.binding(pin), warm_sha256=paired.sha(Path(__file__)))


def process(run):
    samples = run["samples"]
    pid = samples[0]["pid"]
    require(type(pid) is int and pid > 0 and all(row["pid"] == pid for row in samples),
            "warm process changed")
    require(all(a["monotonic_end_ns"] <= b["monotonic_start_ns"]
                for a, b in zip(samples, samples[1:])), "overlapping observations")
    return dict(pid=pid, position=samples[0]["arm_order"], direct_ns=stats(samples, "direct_ns"),
                direct_drift=drift(samples))


def repeatability(pairs, metric):
    # Compare process statistics, never a percentile of pooled observations.
    def change(group):
        a, b = [median(p[arm]["direct_ns"][metric] for p in group) for arm in paired.ARMS]
        return round(100 * (b - a) / a, 4)

    single = [change([p]) for p in pairs]
    first, second = change(pairs[:4]), change(pairs[4:])
    return dict(single_percent=single, first_four_percent=first, last_four_percent=second,
                half_gap_pp=round(abs(first - second), 4),
                single_gap_pp=[round(abs(a - b), 4) for a, b in zip(single[:4], single[4:], strict=True)])


def summarize(root, pin):
    binding = identity(pin)
    require(paired.read(root / "before.json") == paired.read(root / "after.json") == binding,
            "changed identity")
    groups = []
    for i, spec in enumerate(schedule()):
        block = paired.read(root / f"pair-{i:02}.json")
        require(block["binding"] == binding and block["spec"] == spec and block["complete"] is True,
                "missing or substituted warm replicate")
        runs = block["runs"]
        balance24.check_pair(spec, runs)
        if spec["replicate"] == 1:
            pairs = []
            groups.append(dict(round=spec["round"], production=spec["production"],
                               same_build=spec["same_build"], pairs=pairs))
        pairs.append(dict(receipt=paired.digest(block), **{r["binary"]: process(r) for r in runs}))
        if spec["replicate"] == 8:
            for metric in ("median", "p95"):
                groups[-1][metric] = repeatability(pairs, metric)
    return dict(**binding, groups=groups)


def collect(root, pin, paths):
    binding = identity(pin)
    balance24.verify_servers(pin, paths)
    checkpoint(root / "before.json", binding)
    args = SimpleNamespace(samples=41, warmup=3, timeout=15)
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "fixture"
        require(measure.write_fixture(source, 200) == paired.FIXTURE, "wrong fixture")
        for i, spec in enumerate(schedule()):
            binaries = dict(paths)
            if spec["same_build"]:
                binaries["baseline"] = paths["candidate"]
            runs = save24.run_pair(binaries, source, spec["round"], "warm", 200, args,
                                   production=spec["production"], reverse=spec["reverse"])
            path = root / f"pair-{i:02}.json"
            block = dict(binding=binding, spec=spec, runs=runs, complete=False)
            checkpoint(path, block)
            balance24.check_pair(spec, runs)
            checkpoint(path, dict(block, complete=True))
        require(measure.fingerprint(source) == {k: paired.FIXTURE[k] for k in ("fixture_sha256", "fixture_bytes")},
                "modified fixture")
    balance24.verify_servers(pin, paths)
    checkpoint(root / "after.json", identity(pin))
    checkpoint(root / "diagnostic.json", summarize(root, pin))


def replay(root, pin):
    report = summarize(root, pin)
    require(paired.digest(report) == paired.digest(paired.read(root / "diagnostic.json")), "altered diagnostic")
    return report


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
        report = replay(root, pin)
        print(json.dumps(dict(diagnostic=True, digest=paired.digest(report), groups=len(report["groups"]))))


if __name__ == "__main__":
    sys.exit(main())
