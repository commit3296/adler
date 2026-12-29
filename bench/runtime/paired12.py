"""Stage 12 history rehearsal. Requires two native CLIs and two optimized server tests."""
import argparse
import json
from pathlib import Path
import tempfile

from budget08 import require, stats
import history08
import measure
import save08

ARMS = ("baseline", "candidate")
ROUNDS = (1, 2, 3)


def validate(builds):
    measure.check_compatible(builds)
    banners = [builds[arm]["version"].splitlines() for arm in ARMS]
    require(all(b[-1] == "features: impersonate" for b in banners), "wrong features")
    require(banners[0][0] == "adler 0.22.0" and
            banners[1][0] in ("adler 0.23.0-rc.1", "adler 0.23.0"), "wrong build")
    require(builds["baseline"]["sha256"] != builds["candidate"]["sha256"], "same CLI")


def budget(reads, saves):
    validate(reads["binaries"])
    for series in (reads, saves):
        require(series["complete"] and not series["timeouts"], "incomplete or timed out")
        require(series["fixture"]["fixture_sha256"] == history08.DIGEST, "wrong fixture")
        require((series["samples"], series["warmup"]) == (41, 3), "wrong plan")
    require(reads["machine"] == saves["machine"], "different hosts")
    require(set(reads["response_sha256"]) == set(history08.ROUTES), "missing response")
    require([r["round"] for r in reads["rounds"]] == list(ROUNDS), "wrong read rounds")
    require(saves["rounds"] == 3 and len(saves["runs"]) == 24, "wrong save rounds")
    comparisons = []

    def compare(number, operation, pair, metric):
        values = {}
        for arm in ARMS:
            rows = pair[arm]
            require([s["run"] for s in rows] == list(range(4, 45)), "missing or duplicate sample")
            values[arm] = stats(rows, metric)
        delta = {k: values["candidate"][k] / values["baseline"][k] for k in ("median", "p95")}
        comparisons.append(dict(round=number, operation=operation, times_ms=values,
                                change_percent={k: round(100 * (v-1), 2) for k, v in delta.items()},
                                missed=[k for k, v in delta.items() if v > 1.10]))

    for r in reads["rounds"]:
        require(r["complete"] and not r["failures"], "failed read")
        for operation in history08.OPERATIONS:
            compare(r["round"], operation, {a: r["samples"][a][operation] for a in ARMS}, "total_ms")
    for n in ROUNDS:
        for mode in ("cold", "warm"):
            for files in (200, 201):
                pair = {r["binary"]: r["samples"] for r in saves["runs"]
                        if (r["round"], r["mode"], r["files"]) == (n, mode, files) and not r["failure"]}
                require(set(pair) == set(ARMS), "missing save arm")
                for metric in save08.METRICS:
                    compare(n, f"{mode}_{metric[:-3]}_{files}", pair, metric)
    isolated = all(data["isolated"] is True for data in (reads, saves))
    missed = sum(bool(c["missed"]) for c in comparisons)
    return dict(isolated=isolated, comparisons=comparisons, missed=missed,
                within_budget=isolated and not missed)


def run(args):
    paths = dict(baseline=args.previous.resolve(), candidate=args.current.resolve())
    args.samples, args.warmup, args.rounds, args.timeout = 41, 3, 3, 15
    args.output.mkdir()
    args.checkpoint = args.output / "reads.json"
    with tempfile.TemporaryDirectory() as tmp:
        reads = history08.compare(paths, Path(tmp), args, validate=validate)
    history08.checkpoint(args.checkpoint, reads)
    with tempfile.TemporaryDirectory() as tmp:
        saves = save08.measure_all(args, Path(tmp) / "fixture", models=dict.fromkeys(ARMS, 3))
    history08.checkpoint(args.output / "saves.json", saves)
    result = budget(reads, saves)
    history08.checkpoint(args.output / "budget.json", result)
    print(json.dumps(dict(comparisons=len(result["comparisons"]), missed=result["missed"],
                          within_budget=result["within_budget"])))
    if not result["within_budget"]:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("previous", "current", "baseline", "candidate", "output"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--isolated", action="store_true", help="operator confirms a dedicated host")
    run(parser.parse_args())
