"""Audit stage 08 receipts offline. A missed target is data, never a CI failure."""
import argparse
import json
import math
from pathlib import Path
from statistics import median

import history08

ROUNDS = (1, 2, 3)
MODES = ("cold", "warm")
STATS = ("median", "p95")


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def stats(samples, key):
    values = sorted(row[key] for row in samples)
    require(len(values) == 41 and all(type(v) in (float, int) and math.isfinite(v) and v > 0
                                      for v in values), f"invalid samples for {key}")
    return dict(median=median(values), p95=values[38], max=values[-1])


def before_diagnostics(campaigns):
    """Separate two-build comparison. Never used to qualify the release budget."""
    pairs = []
    for number, r in enumerate((r for c in campaigns for r in c["rounds"]), 1):
        if any(f["variant"] in ("before", "candidate") for f in r["failures"]):
            continue
        for operation in history08.OPERATIONS:
            times = {}
            peak = {}
            for variant in ("before", "candidate"):
                raw = r["samples"][variant][operation]
                require([s["run"] for s in raw] == list(range(4, 45)), "missing or duplicate read")
                times[variant] = stats(raw, "total_ms")
                peak[variant] = stats(raw, "peak_rss_bytes")["max"]
            change = {s: round(100 * (times["candidate"][s] / times["before"][s] - 1), 2)
                      for s in STATS}
            pairs.append(dict(round=number, operation=operation, times_ms=times,
                              change_percent=change, peak_rss_bytes=peak))
    return pairs


def compare(reads, saves, retry=None):
    for data in (reads, saves):
        require((data["samples"], data["warmup"]) == (41, 3), "sample plan mismatch")
        require(data["fixture"]["fixture_sha256"] == history08.DIGEST, "unreviewed input")
    require(reads["machine"] == saves["machine"], "host mismatch")
    history08.check_builds(reads["binaries"])
    require(saves["features"] == ["impersonate"]
            and reads["binaries"]["candidate"]["version"].splitlines()[-1] == "features: impersonate",
            "feature mismatch")

    baseline, candidate = (saves["builds"][side] for side in ("baseline", "candidate"))
    require(baseline["sha256"] != candidate["sha256"]
            and baseline["core_features"] == candidate["core_features"]
            and "impersonate" in baseline["core_features"]
            and baseline["profile"] == candidate["profile"]
            and baseline["profile"]["opt_level"] == "3" and baseline["profile"]["test"],
            "invalid save builds")

    campaigns = [reads]
    if retry is not None:
        require(not reads["complete"] and len(retry["rounds"]) == 1, "unexpected retry")
        for field in ("samples", "warmup", "machine", "method", "fixture", "binaries", "isolated"):
            require(reads[field] == retry[field], "retry mismatch: " + field)
        campaigns.append(retry)
    blockers = []
    if not all(d["isolated"] is True for d in (reads, saves)):
        blockers.append("shared_host")
    result = dict(blockers=blockers, timeouts=sum(c["timeouts"] for c in campaigns) + saves["timeouts"],
                  threshold_percent=10, comparisons=[], decision="retain_safe_reader")
    if result["timeouts"] or not reads["complete"] or not saves["complete"]:
        blockers.append("incomplete_or_timeout")
        if not saves["complete"]:
            return result

    def add(operation, mode, number, reference, pair, key):
        timing = []
        rss = []
        for run in pair:
            require([s["run"] for s in run["samples"]] == list(range(4, 45)), "sample sequence")
            values = stats(run["samples"], key)
            require(all(run["summary"][key][k] == v for k, v in values.items()),
                    "inconsistent latency summary")
            timing.append(values)
            peak = run["peak_rss_bytes"]
            require(type(peak) == int and peak > 0, "invalid RSS")
            rss.append(peak)
        base, candidate = timing
        change = {s: round(100 * (candidate[s] / base[s] - 1), 2) for s in STATS}
        missed = [s for s in STATS if candidate[s] > base[s] * 1.1]
        result["comparisons"].append(dict(operation=operation, mode=mode, round=number,
                                          reference=reference, reference_ms=base,
                                          candidate_ms=candidate, peak_rss_bytes=rss,
                                          change_percent=change, missed=missed))

    require([r["round"] for r in reads["rounds"]] == list(ROUNDS), "read rounds")
    for campaign in campaigns:
        rounds = campaign["rounds"]
        require(not campaign.get("invalid"), "mutation during experiment")
        require(campaign["complete"] == all(r["complete"] for r in rounds), "read completion")
        require(campaign["timeouts"] == sum(r["timeouts"] for r in rounds), "timeout total")
    result["excluded_rounds"] = []
    for number, r in enumerate((r for c in campaigns for r in c["rounds"]), 1):
        require(r["timeouts"] == sum(f["timeout"] for f in r["failures"]), "timeout count")
        require(r["complete"] == (not r["failures"]), "failed read")
        if not r["complete"]:
            for variant, operations in r["samples"].items():
                for op, rows in operations.items():
                    require(history08.summarize(rows) == r["summary"][variant][op], "partial summary")
            result["excluded_rounds"].append(dict(round=number, failures=r["failures"]))
            continue
        for mode in MODES:
            for op, ref in (("list", "v19"), ("get", "v20")):
                name = f"{mode}_{op}"
                runs = {}
                for variant in reads["binaries"]:
                    raw = r["samples"][variant][name]
                    summary = r["summary"][variant][name]
                    require([s["run"] for s in raw] == list(range(4, 45)), "missing or duplicate read")
                    require(history08.summarize(raw) == summary, "read summary mismatch")
                    for sample in raw:
                        require(math.isclose(sample["total_ms"], sample["headers_ms"] + sample["body_ms"])
                                and sample["bytes"] > 0, "invalid transfer")
                    runs[variant] = dict(samples=raw, summary=summary,
                                         peak_rss_bytes=summary["peak_rss_bytes"]["max"])
                add(op, mode, number, ref, [runs[ref], runs["candidate"]], "total_ms")
    if "before" in reads["binaries"]:
        result["before_diagnostics"] = before_diagnostics(campaigns)

    runs = {(r["round"], r["mode"], r["files"], r["binary"]): r for r in saves["runs"]}
    require(len(runs) == len(saves["runs"]) == 24, "save rounds")
    for n in ROUNDS:
        for mode in MODES:
            for count in (200, 201):
                pair = [runs[n, mode, count, side] for side in ("baseline", "candidate")]
                require(not any(r["failure"] for r in pair), "failed save")
                for operation, key in (("save", "save_prune_ms"), ("reload", "direct_ms")):
                    add(f"{operation}_{count}", mode, n, "v20", pair, key)
    if any(row["missed"] for row in result["comparisons"]):
        blockers.append("latency_budget")
    if not blockers:
        result["decision"] = "within_measured_budgets"
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("reads", "saves"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--retry", type=Path, help="one separate diagnostic round after failure")
    args = parser.parse_args()
    print(json.dumps(compare(json.loads(args.reads.read_bytes()),
                             json.loads(args.saves.read_bytes()),
                             json.loads(args.retry.read_bytes()) if args.retry else None), indent=2))
