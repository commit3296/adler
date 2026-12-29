"""Stage 08. Validate the fictional experiment before collecting candidate answers."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import compare
import controls23
import lab08
import policy23
import replay22
import replay23
import snapshot
from baseline23 import SOURCE
from fixtures08 import digest, encode
from merge_audit import read_json

OUT = compare.ROOT / "docs/evidence/v0.23.0/stage08"
FREEZE = OUT / "preflight.json"
RESULT = OUT / "result.json"
REVIEWS = OUT / "reviews.json"


def render(value):
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def verify(path, value):
    if path.read_bytes() != render(value):
        raise ValueError(f"stale stage 08 receipt: {path.name}")


def score(rows, answers):
    expected = {r["id"]: r["expected"] for r in rows}
    if not expected or len(expected) != len(rows) or answers.keys() != expected.keys():
        raise ValueError("incomplete or extra control responses")
    errors = [key for key, target in expected.items() if answers[key] != target]
    if errors:
        raise ValueError(f"{len(errors)} control mismatches, first ID {errors[0]}")
    return dict(matched=len(rows), outcomes=dict(Counter(answers.values())),
                answers_sha256=digest(encode(answers)))


def preflight(rows):
    design = controls23.preflight(rows)
    # Give a status-only classifier the most favorable answer for every code,
    # even on the held-out partition. It still has to fail the real scorer.
    cells = defaultdict(Counter)
    for row in rows:
        cells[row["fixture"]["status"]][row["expected"]] += 1
    best = {code: counts.most_common(1)[0][0] for code, counts in cells.items()}
    predictions = {r["id"]: best[r["fixture"]["status"]] for r in rows}
    try:
        score(rows, predictions)
    except ValueError:
        pass
    else:
        raise ValueError("status alone predicts all targets")

    batch = replay22.requests(rows)
    dummy = [dict(id=r["id"], sha256=r["fixture_sha256"], outcome="uncertain") for r in rows]
    lab08.join(batch, dummy)
    for fault in (dummy[1:], [dict(dummy[0], sha256="0" * 64), *dummy[1:]]):
        try:
            lab08.join(batch, fault)
        except ValueError:
            continue
        raise ValueError("missing or stale response accepted")
    return dict(schema_version=1, base_source=SOURCE, design=design,
                adapters=replay23.preflight(), policy=policy23.check(),
                status_only_max=sum(max(c.values()) for c in cells.values()),
                status_only_rejected=True, missing_rejected=True, stale_rejected=True,
                historical_pairs_sha256=snapshot.digest(policy23.PAIRS))


def historical(current, votes, reviews):
    # Keep all registry provenance and comparability checks. Legacy per-ID
    # counters double-count conflicting labels, so decide changes by group.
    baseline = compare.load(snapshot.HERE / "history/v0.20.0.json")
    comparison = compare.compare(baseline, current, read_json(snapshot.HERE / "input_review.json"))
    if comparison["status"] == "incomparable" or current["release_commit"] is not None:
        raise ValueError("incomparable candidate snapshot")
    if {r["id"]: r["observed"] for r in current["cases"]} != {
            r["id"]: r["candidate"]["outcome"] for r in votes}:
        raise ValueError("snapshot and fresh vote replay disagree")
    if not isinstance(reviews, dict) or set(reviews) != {"approved"} or not isinstance(reviews["approved"], list):
        raise ValueError("invalid change reviews")
    result = policy23.evaluate(votes, reviews["approved"])
    if result["violations"]:
        raise ValueError(result)
    return result


def run(rows, current_path):
    verify(FREEZE, preflight(rows))
    current = compare.load(current_path) if current_path else snapshot.snapshot(compare.ROOT)
    history = historical(current, replay23.votes(), read_json(REVIEWS))
    answers = replay23.controls(rows)
    return dict(schema_version=1, usage="regression_only", independent_support=0,
                preflight_sha256=snapshot.digest(FREEZE), reviews_sha256=snapshot.digest(REVIEWS),
                decision_source_sha256=snapshot.digest(compare.ROOT / "adler-core/src/site.rs"),
                historical=history, controls=score(rows, answers),
                by_split={split: dict(Counter(answers[r["id"]] for r in rows if r["split"] == split))
                          for split in sorted({r["split"] for r in rows})})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preflight", action="store_true", help="print the design before replay")
    mode.add_argument("--check", action="store_true", help="also verify the candidate receipt")
    parser.add_argument("--snapshot", type=Path, help="reuse the current CI registry snapshot")
    args = parser.parse_args()
    cases = controls23.rows()
    report = preflight(cases) if args.preflight else run(cases, args.snapshot)
    if args.check:
        verify(RESULT, report)
    print(render(report).decode(), end="")
