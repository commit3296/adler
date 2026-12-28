"""Paired offline evaluation of saved observations. No forecasts or live-site weights."""

from collections import Counter
import re

FAMILIES = ("both_body_kinds", "one_body_kind", "status_only", "redirect", "username")
SPLITS = ("development", "sealed")
TRUTH = {"present": "found", "absent": "not_found"}
RETURNED = {"found", "not_found", "uncertain"}
ERRORS = {"failed", "missing"}
SIDES = ("baseline", "candidate")


def _ratio(n, d):
    return n / d if d else None


def _check_manifest(cases):
    # cohort06 validates source templates, arrays, labels and fixture contents.
    by_id = {}
    for case in cases:
        key = case["id"]
        if not isinstance(key, str) or not key.strip() or key in by_id:
            raise ValueError(f"invalid or duplicate case ID {key!r}")
        if (case["family"] not in FAMILIES or case["split"] not in SPLITS
                or not case["source_group"] or type(case["disputed"]) is not bool
                or case["reference"] not in (*TRUTH, "indeterminate")
                or case["expected"] not in {"uncertain", TRUTH.get(case["reference"], "uncertain")}
                or not re.fullmatch("[a-f0-9]{64}", case["fixture_sha256"])):
            raise ValueError(f"invalid reference or metadata for {key}")
        if case["exclusion"] is not None and not case["exclusion"].strip():
            raise ValueError(f"missing exclusion reason for {key}")
        by_id[key] = case
    for case in cases:
        parent = by_id.get(case["parent"])
        if case["variant"] is None:
            if case["parent"] is not None:
                raise ValueError("unexpected parent on primary case")
        elif (not parent or parent["variant"] is not None
              or any(case[k] != parent[k] for k in ("family", "source_group", "split", "reference"))):
            raise ValueError(f"unlinked variant {case['id']}")
    return {key: case for key, case in by_id.items() if case["exclusion"] is None}


def _index(eligible, results):
    index = {}
    for result in results:
        key = result["id"]
        if key in index or key not in eligible:
            raise ValueError(f"unexpected or duplicate observation {key}")
        if result["fixture_sha256"] != eligible[key]["fixture_sha256"]:
            raise ValueError(f"fixture mismatch for {key}")
        outcome, reason, stage = (result[k] for k in ("outcome", "reason", "stage"))
        if (outcome not in RETURNED | ERRORS
                or any(v is not None and (not isinstance(v, str) or not v.strip())
                       for v in (reason, stage))
                or (outcome in ERRORS) != (stage is not None)):
            raise ValueError(f"invalid observation for {key}")
        index[key] = dict(outcome=outcome, reason=reason, stage=stage)
        if reason == "mixed_rows":
            counts = result.get("mixed_counts")
            expected_rows = len(eligible[key]["fixture"]["outcomes"])
            if (outcome != "uncertain" or not isinstance(counts, dict) or counts.keys() != RETURNED
                    or any(type(n) is not int or n < 0 for n in counts.values())
                    or sum(counts.values()) != expected_rows or max(counts.values()) == expected_rows):
                raise ValueError(f"invalid mixed row counts for {key}")
            index[key]["mixed_counts"] = counts
        elif "mixed_counts" in result:
            raise ValueError(f"unexpected mixed counts for {key}")
    return index


def _classify(case, outcome):
    if outcome in ERRORS or outcome == "uncertain":
        return outcome
    if case["disputed"]:
        return "disputed"
    if case["reference"] == "indeterminate":
        return "definite_on_indeterminate"
    return "correct" if TRUTH[case["reference"]] == outcome else "wrong"


def _pair(case, runs):
    row = {k: case[k] for k in ("id", "fixture_sha256", "family", "condition", "split",
                               "source_group", "reference", "expected", "variant", "parent", "disputed")}
    for side in SIDES:
        row[side] = runs[side].get(case["id"], dict(outcome="missing", reason="no_record",
                                                   stage="unattempted"))
    before, after = (_classify(row, row[side]["outcome"]) for side in SIDES)
    row["transition"] = f"{before}_to_{after}"
    row["changed"] = row["baseline"] != row["candidate"]
    return row


def _measure(rows, side):
    # Disputed rows stay in execution totals, never in the truth table.
    matrix = {name: dict.fromkeys(sorted(RETURNED | ERRORS), 0)
              for name in (*TRUTH, "indeterminate", "disputed")}
    stages = {kind: Counter() for kind in sorted(ERRORS)}
    reasons = {name: Counter() for name in matrix}
    mixed_counts = dict.fromkeys(sorted(RETURNED), 0)
    required = violations = returned = mixed_rows = 0
    for row in rows:
        ref = "disputed" if row["disputed"] else row["reference"]
        obs = row[side]
        outcome = obs["outcome"]
        matrix[ref][outcome] += 1
        if outcome in ERRORS:
            stages[outcome][obs["stage"]] += 1
        else:
            returned += 1
        if outcome == "uncertain":
            reasons[ref][obs["reason"] or "unspecified"] += 1
        if obs["reason"] == "mixed_rows":
            mixed_rows += 1
            for kind, n in obs["mixed_counts"].items():
                mixed_counts[kind] += n
        if row["expected"] == "uncertain":
            required += 1
            violations += int(outcome in TRUTH.values() or obs["reason"] == "mixed_rows")

    pos, neg = matrix["present"], matrix["absent"]
    tp, fn = pos["found"], pos["not_found"]
    fp, tn = neg["found"], neg["not_found"]
    present, absent = sum(pos.values()), sum(neg.values())
    decided = tp + fn + fp + tn
    return {
        "eligible": len(rows), "attempted": len(rows) - stages["missing"]["unattempted"],
        "returned": returned, "missing": sum(stages["missing"].values()),
        "failed": sum(stages["failed"].values()), "errors_by_stage": stages,
        "mandatory_abstentions": required, "definite_when_abstention_required": violations,
        "mixed_rows": mixed_rows, "mixed_counts": mixed_counts,
        "matrix": matrix, "abstention_reasons": reasons,
        "binary": dict(eligible=present + absent, present=present, absent=absent,
                       tp=tp, tn=tn, fp=fp, fn=fn, decided=decided, correct=tp + tn),
        "rates": {
            "correct_per_eligible_label": _ratio(tp + tn, present + absent),
            "coverage": _ratio(decided, present + absent),
            "present_coverage": _ratio(tp + fn, present),
            "absent_coverage": _ratio(tn + fp, absent),
            "tp_per_present": _ratio(tp, present), "fp_per_absent": _ratio(fp, absent),
            "precision": _ratio(tp, tp + fp), "accuracy_decided": _ratio(tp + tn, decided),
            "recall_decided": _ratio(tp, tp + fn), "fpr_decided": _ratio(fp, fp + tn),
        },
    }


def _summary(rows):
    return {side: _measure(rows, side) for side in SIDES}


def _macro(families, side):
    # Each represented family contributes once. Report the support of each mean.
    rates = [group[side]["rates"] for group in families.values() if group["supported"]]
    result = {}
    for metric in _measure([], side)["rates"]:
        values = [r[metric] for r in rates if r[metric] is not None]
        result[metric] = dict(mean=_ratio(sum(values), len(values)), families=len(values))
    return result


def _split(rows, violations, split):
    primary = [r for r in rows if r["variant"] is None]
    families = {}
    for family in FAMILIES:
        group = [r for r in primary if r["family"] == family]
        controls = {r["expected"] for r in group if not r["disputed"]}
        families[family] = dict(supported=controls == RETURNED,
                                source_groups=len({r["source_group"] for r in group}),
                                **_summary(group))
        for ref in TRUTH:
            binary = [r for r in group if r["reference"] == ref and not r["disputed"]]
            before, after = (sum(r[s]["outcome"] in TRUTH.values() for r in binary) for s in SIDES)
            if after < before:
                violations.append(f"{split}/{family}/{ref}: class coverage dropped")
    sources = {}
    for source in sorted({row["source_group"] for row in primary}):
        group = [r for r in primary if r["source_group"] == source]
        sources[source] = {side: _measure(group, side)["binary"] for side in SIDES}
    return {
        "row_weighted": _summary(primary), "families": families, "sources": sources,
        "macro": {side: _macro(families, side) for side in SIDES},
        "unevaluated_families": [k for k, v in families.items() if not v["supported"]],
        "variants": _summary([r for r in rows if r["variant"] is not None]),
    }


def compare(cases, baseline, candidate):
    """Join by ID and digest. Missing observations cannot shrink the denominator."""
    eligible = _check_manifest(cases)
    runs = {"baseline": _index(eligible, baseline), "candidate": _index(eligible, candidate)}
    rows = [_pair(eligible[key], runs) for key in sorted(eligible)]
    violations = []
    if not any(row["variant"] is None for row in rows):
        violations.append("empty primary cohort")
    sources = [{r["source_group"] for r in cases if r["split"] == split} for split in SPLITS]
    overlap = sorted(sources[0] & sources[1])
    if overlap:
        violations.append("cross-split source overlap")
    for row in rows:
        for side in SIDES:
            outcome = row[side]["outcome"]
            if outcome in ERRORS:
                violations.append(f"{row['id']}: {side} {outcome}")
        observed = row["candidate"]["outcome"]
        if row["candidate"]["reason"] == "mixed_rows":
            violations.append(f"{row['id']}: mixed_rows in candidate")
        if observed in RETURNED and observed != row["expected"]:
            if row["expected"] == "uncertain":
                violations.append(f"{row['id']}: mandatory abstention violated")
            elif not row["disputed"]:
                violations.append(f"{row['id']}: expected {row['expected']}, got {observed}")

    splits = {s: _split([r for r in rows if r["split"] == s], violations, s) for s in SPLITS}
    return {
        "requested": len(cases), "eligible": len(rows),
        "excluded": {c["id"]: c["exclusion"] for c in cases if c["exclusion"] is not None},
        "disputed": sum(r["disputed"] for r in rows),
        "primary": sum(r["variant"] is None for r in rows),
        "variants": sum(r["variant"] is not None for r in rows),
        "source_overlap": overlap, "splits": splits,
        "generalization": "unknown",
        "uncertainty": "Synthetic source groups are not a random sample. No population interval.",
        "execution": _summary(rows),
        "transition_counts": Counter(r["transition"] for r in rows), "transitions": rows,
        "review_required": [r["id"] for r in rows if r["changed"]], "violations": violations,
    }
