#!/usr/bin/env python3
"""Score normalized local results against every labelled case in ground-truth.tsv."""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
GROUND_TRUTH = BENCH_DIR / "ground-truth.tsv"
RESULTS_DIR = BENCH_DIR / "results"
REPORT_PATH = BENCH_DIR / "RESULTS.md"
TOOLS = ("adler", "sherlock", "maigret", "blackbird", "snoop")
LABELS = ("found", "notfound")
COUNTERS = {
    ("found", "found"): "tp",
    ("found", "notfound"): "fn",
    ("notfound", "found"): "fp",
    ("notfound", "notfound"): "tn",
}


def read_ground_truth() -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    for number, line in enumerate(GROUND_TRUTH.read_text(encoding="utf-8").splitlines(), 1):
        if not line or line.startswith("#"):
            continue
        where = f"{GROUND_TRUTH}:{number}"
        parts = line.split("\t")
        if len(parts) != 3 or any(not p or p != p.strip() for p in parts):
            raise ValueError(f"{where}: expected three nonempty tab-separated fields")
        user, site, expected = parts
        if expected not in LABELS:
            raise ValueError(f"{where}: invalid truth label {expected!r}")
        if (user, site) in out:
            raise ValueError(f"{where}: duplicate case {(user, site)!r}")
        out[user, site] = expected
    if not out:
        raise ValueError(f"{GROUND_TRUTH}: no labelled cases")
    return out


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def reject_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant {value}")


def validate_run(data: dict, user: str) -> None:
    if not isinstance(data, dict) or data.get("username", user) != user:
        raise ValueError(f"invalid result for {user!r}")
    error = data.get("error")
    if error is not None and (not isinstance(error, str) or not error.strip()):
        raise ValueError(f"{user!r}: invalid error field")
    verdicts = data.get("verdicts", {} if error else None)
    if not isinstance(verdicts, dict):
        raise ValueError(f"{user!r}: expected verdicts object")
    for site, verdict in verdicts.items():
        if isinstance(site, str) and (not site or site.strip() != site):
            raise ValueError(f"{user!r}: invalid site {site!r}")
        if verdict not in ("found", "notfound", "uncertain", None):
            raise ValueError(f"{(user, site)!r}: invalid verdict {verdict!r}")
    elapsed = data.get("wall_clock_seconds")
    if elapsed is not None and (
        type(elapsed) not in (int, float) or not 0 <= elapsed <= sys.float_info.max
    ):
        raise ValueError(f"{user!r}: invalid wall_clock_seconds")


def load_result(path: Path, tool: str) -> dict:
    try:
        data = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
        if not isinstance(data, dict) or data.get("tool", tool) != tool:
            raise ValueError(f"expected a result object for {tool}")
        user = data.get("username")
        if not isinstance(user, str) or not user or user.strip() != user:
            raise ValueError("expected a username")
        validate_run(data, user)
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return data


def gather_tool_results(tool: str) -> dict[str, dict]:
    tool_dir = RESULTS_DIR / tool
    try:
        paths = sorted(tool_dir.iterdir())
    except FileNotFoundError:
        return {}
    out: dict[str, dict] = {}
    for path in paths:
        if path.suffix != ".json" or path.name.endswith(".raw.json"):
            continue
        data = load_result(path, tool)
        user = data["username"]
        if user in out:
            raise ValueError(f"{path}: duplicate result for {user!r}")
        out[user] = data
    return out


def ratio(n: int, d: int) -> float | None:
    return n / d if d else None


def score(truth: dict[tuple[str, str], str], results: dict[str, dict]) -> dict:
    if not truth:
        raise ValueError("no labelled cases")
    for user, data in results.items():
        validate_run(data, user)
    counts = dict.fromkeys(("tp", "fn", "fp", "tn", "uncertain", "missing", "errored"), 0)
    timed = {}
    for (user, site), expected in truth.items():
        if expected not in LABELS:
            raise ValueError(f"{(user, site)!r}: invalid truth label {expected!r}")
        data = results.get(user, {})
        if data.get("error"):
            counts["errored"] += 1
            counts["missing"] += 1
            continue
        verdict = data.get("verdicts", {}).get(site)
        if verdict is None:
            counts["missing"] += 1
            continue
        if verdict == "uncertain":
            counts["uncertain"] += 1
        else:
            counts[COUNTERS[expected, verdict]] += 1
        if data.get("wall_clock_seconds") is not None:
            timed[user] = data["wall_clock_seconds"]

    positive = sum(label == "found" for label in truth.values())
    negative = len(truth) - positive
    decided_positive = counts["tp"] + counts["fn"]
    decided_negative = counts["tn"] + counts["fp"]
    decided = decided_positive + decided_negative
    if decided + counts["uncertain"] + counts["missing"] != len(truth):
        raise ValueError("labelled case accounting mismatch")

    return {
        **counts,
        "total": len(truth), "decided": decided,
        "positive": positive, "negative": negative,
        "coverage": ratio(decided, len(truth)),
        "positive_coverage": ratio(decided_positive, positive),
        "negative_coverage": ratio(decided_negative, negative),
        "recall": ratio(counts["tp"], decided_positive),
        "precision": ratio(counts["tp"], counts["tp"] + counts["fp"]),
        "false_positive_rate": ratio(counts["fp"], decided_negative),
        "mean_wall_seconds": statistics.mean(timed.values()) if timed else None,
        "users_scored": len(timed),
    }


def fmt_pct(x: float | None) -> str:
    return "—" if x is None else f"{x:.1%}"


def report(scores: dict[str, dict]) -> str:
    rows = [
        "# Benchmark results", "",
        "All labelled cases from `ground-truth.tsv` are included. "
        "Errors count affected cases and are included in Missing.", "",
        "| Tool | Labelled | Decided | TP | FN | FP | TN | Uncertain | Missing | Errors |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for tool, s in scores.items():
        rows.append(
            f"| **{tool}** | {s['total']} | {s['decided']} | {s['tp']} | {s['fn']} | "
            f"{s['fp']} | {s['tn']} | {s['uncertain']} | {s['missing']} | {s['errored']} |"
        )
    rows.extend([
        "", "## Coverage and decision rates", "",
        "| Tool | Coverage | Positive coverage | Negative coverage | Decided recall | Precision | Decided FPR | Timed runs | Mean wall |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for tool, s in scores.items():
        wall = s["mean_wall_seconds"]
        mean = "—" if wall is None else f"{wall:.2f}s"
        rows.append(
            f"| **{tool}** | {fmt_pct(s['coverage'])} | "
            f"{fmt_pct(s['positive_coverage'])} ({s['tp'] + s['fn']}/{s['positive']}) | "
            f"{fmt_pct(s['negative_coverage'])} ({s['tn'] + s['fp']}/{s['negative']}) | "
            f"{fmt_pct(s['recall'])} | {fmt_pct(s['precision'])} | "
            f"{fmt_pct(s['false_positive_rate'])} | {s['users_scored']} | {mean} |"
        )
    rows.extend([
        "",
        "- Coverage divides binary decisions by labelled cases, overall and within each truth class.",
        "- Decided recall is TP / (TP + FN). Decided FPR is FP / (TN + FP). Precision is TP / (TP + FP).",
        "- Uncertain records an abstention. Missing includes absent runs, absent sites, null verdicts and failed runs.",
        "- Each successful timed run with a matching non-null verdict contributes once to Mean wall.",
        "- A dash marks an undefined rate or unavailable timing. Compare coverage before interpreting rates.",
        "",
        "See `bench/README.md` for the dataset limitations.",
    ])
    return "\n".join(rows) + "\n"


def main() -> int:
    try:
        truth = read_ground_truth()
        scores = {tool: score(truth, gather_tool_results(tool)) for tool in TOOLS}
        REPORT_PATH.write_text(report(scores), encoding="utf-8")
    except (OSError, ValueError) as exc:
        print(f"benchmark analysis failed: {exc}", file=sys.stderr)
        return 2
    if all(s["missing"] == s["total"] for s in scores.values()):
        print("benchmark has no matching verdicts", file=sys.stderr)
        return 2
    print(f"wrote {REPORT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
