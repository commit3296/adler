"""Verify and format a saved two-build measurement without launching either CLI."""

import argparse
import json
from pathlib import Path
import re
import tempfile

import measure


METRICS = {
    "startup_ms": "Ready (ms)",
    "history_ms": "Read history (ms)",
    "shutdown_ms": "Exit (ms)",
    "cpu_ms": "Process CPU (ms)",
    "peak_rss_bytes": "Peak RSS (MiB)",
}


def require(valid, message):
    if not valid:
        raise ValueError(message)


def validate(data):
    require(data["schema_version"] == 1 and data["method"] == measure.METHOD,
            "unrecognized measurement method")
    require(data["profile"] in ("debug", "release"), "unknown profile")
    for key, minimum in (("samples", 1), ("warmup", 0)):
        require(type(data[key]) is int and data[key] >= minimum, f"invalid {key}")
    for field in ("cpu", "arch", "os", "python"):
        value = data["machine"][field]
        require(isinstance(value, str) and value.strip(), f"missing {field}")
    for field in ("logical_cpus", "memory_bytes"):
        value = data["machine"][field]
        require(type(value) is int and value > 0, f"invalid {field}")
    builds = data["binaries"]
    require(set(builds) == set(measure.RUNS), "expected a pair of binaries")
    for build in builds.values():
        require(re.fullmatch("[0-9a-f]{64}", build["sha256"]), "invalid binary digest")
        require(build["version"].startswith("adler "), "missing Adler version")
    measure.check_compatible(builds)
    require(set(data["workloads"]) == set(measure.WORKLOADS), "wrong workload set")
    with tempfile.TemporaryDirectory() as tmp:
        for name, count in measure.WORKLOADS.items():
            workload = data["workloads"][name]
            expected = measure.write_fixture(Path(tmp) / name, count)
            require(all(workload[k] == v for k, v in expected.items()), f"{name} fixture mismatch")
            for key in measure.RUNS:
                run = workload[key]
                require(len(run["samples"]) == data["samples"], f"{name}/{key} incomplete")
                summary = measure.summarize(run["samples"])
                require(("history_ms" in summary) == bool(count), f"{name}/{key} wrong metrics")
                require(summary == run["summary"], f"{name}/{key} summary mismatch")


def table(data):
    validate(data)
    lines = [
        "| Workload | Metric | Baseline median | Candidate median | Median change | Baseline p95 | Candidate p95 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name in measure.WORKLOADS:
        work = data["workloads"][name]
        for key, label in METRICS.items():
            if key not in work["baseline"]["summary"]:
                continue
            before, after = [work[build]["summary"][key] for build in measure.RUNS]
            unit = 1024 ** 2 if key == "peak_rss_bytes" else 1
            delta = after["median"] / before["median"] - 1
            lines.append(f'| {name} | {label} | {before["median"]/unit:.2f} | '
                         f'{after["median"]/unit:.2f} | {delta:+.1%} | '
                         f'{before["p95"]/unit:.2f} | {after["p95"]/unit:.2f} |')
    return "\n".join(lines)


def unique(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, f"duplicate key {key}")
        obj[key] = value
    return obj


def load(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("measurement", type=Path)
    args = parser.parse_args()
    try:
        print(table(load(args.measurement)))
    except (AttributeError, ValueError, KeyError, TypeError, OSError, OverflowError) as error:
        parser.error(f"invalid measurement: {error}")
