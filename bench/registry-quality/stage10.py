"""Recompute stage 10 tables from the reviewed observations and verify live regressions."""
import argparse
import json

import freeze22
import gates22
import holdout22
import lab06
import lab08
import paired22
import replay22
from fixtures08 import HERE, digest
from merge_audit import read_json
from snapshot import digest as file_digest

DIRECTORY = HERE / "stage10"
PAIRS = DIRECTORY / "pairs.json"
TABLES = DIRECTORY / "tables.json"
LOCK = "fd1c16ec90aff8c98cba6b91519a518f438529cfa3cb62bb3d27dc3c8816f547"
REVIEWED = ()


def tables(suites):
    receipt = holdout22.check()
    if receipt["status"] != "regression_only":
        raise ValueError("no recorded first use")
    gate = gates22.evaluate(suites, REVIEWED)
    if not gate["release"]:
        raise ValueError(gate)
    original = {r["id"] for r in lab06.datasets()["saved_projections"]
                if r["split"] == "sealed" and r["variant"] is None}
    subset = [r for r in suites["saved_projections"] if r["id"] in original]
    return dict(sealed_saved_without_variants=paired22.compare(subset)["overall"],
                schema_version=1, baseline=replay22.BASE, freeze=receipt,
                candidate_source="78f84ff6534fe9e1ae55324e41d1aa7874b0d3f7",
                release_binary_sha256=read_json(HERE / "stage01/baseline.json")["binary_sha256"],
                pairs_sha256=digest(replay22.render(suites) + "\n"), gate=gate,
                suites={name: paired22.compare(rows) for name, rows in suites.items()})


def live(suites):
    groups = freeze22.build()[1]
    controls = replay22.requests(groups["primary"])
    saved = replay22.requests(groups["saved"])
    left, right = lab08.run(controls, saved)
    results = {"primary": lab08.join(controls, left), "saved": lab08.join(saved, right)}
    for name, replies in results.items():
        expected = {r["id"]: r for r in suites[name]}
        for row in groups[name]:
            key = row["id"]
            if name == "primary":
                lab08.control(row, replies[key])
                observed = replies[key]["outcome"]
            else:
                observed = replay22.candidate_saved(row, replies[key], expected[key]["release_revision"])
            if expected[key]["candidate"] != dict(state="returned", outcome=observed):
                raise ValueError("candidate changed")
    index = {r["id"]: r for r in saved}
    for row in groups["accounting"]:
        replay22.drop_reply(row, results["saved"], index)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    data = read_json(PAIRS)
    report = tables(data)
    rendered = json.dumps(report, sort_keys=True, indent=1, allow_nan=False)
    if args.check:
        if file_digest(PAIRS) != LOCK or TABLES.read_bytes() != (rendered + "\n").encode():
            raise ValueError("comparison evidence drift")
        print(json.dumps(report["gate"], indent=2))
    else:
        print(rendered)
    if args.live:
        live(data)
