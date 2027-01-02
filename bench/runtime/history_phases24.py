"""Explain one replayed Q12 campaign. Never pool rounds or issue a new verdict."""
import argparse
import json
from pathlib import Path
from statistics import median

import paired24 as paired
from budget08 import require, stats
from warm24 import drift


def phases(series):
    rows = []
    for run in series["runs"]:
        samples = run["samples"]
        row = {key: run[key] for key in ("mode", "files", "binary", "round")}
        row["direct_drift"] = drift(samples)
        row["order"] = [
            dict(position=position, count=len(group), direct_median_ns=median(r["direct_ns"] for r in group))
            for position in (0, 1)
            if (group := [r for r in samples if r["arm_order"] == position])
        ]
        for field in ("save_ns", "prune_ns", "direct_ns"):
            row[field] = stats(samples, field)
        # Resolve the actual ranked observation. Summing phase p95s would
        # generally select two different samples and yield a false total.
        ranked = sorted(samples, key=lambda r: r["save_ns"] + r["prune_ns"])
        row["save_prune"] = {
            metric: {key: ranked[index][key] for key in ("run", "arm_order", "save_ns", "prune_ns")}
            for metric, index in (("median", 20), ("p95", 38))
        }
        rows.append(row)
    return rows


def explain(root):
    directory = root / "series"
    budget = paired.replay(root / "manifest.json", directory)
    report = dict(diagnostic=True, run_id=budget["run_id"], manifest_sha256=budget["manifest_sha256"])
    for name, section in (("saves", "historical"), ("production", "production")):
        data = paired.read(directory / (name + ".json"))
        require(paired.digest(data) == budget["receipts"][name], "receipt changed after replay")
        compared = {(r["round"], r["operation"]): r for r in budget[section]["comparisons"]}
        report[name] = phases(data)
        for row in report[name]:
            key = (row["round"], f"{row['mode']}_save_prune_{row['files']}")
            expected = compared[key]["times_ns"][row["binary"]]
            for metric, sample in row["save_prune"].items():
                require(sample["save_ns"] + sample["prune_ns"] == expected[metric], "rank mismatch")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    print(json.dumps(explain(parser.parse_args().campaign), indent=2, allow_nan=False))
