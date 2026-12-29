"""Stage 10 paired tables. The caller supplies one joined, input-bound suite."""
from collections import Counter, defaultdict

TRUTH = {"present": "found", "absent": "not_found"}
DEFINITE = frozenset(TRUTH.values())
STATES = ("returned", "missing", "failed", "excluded", "disputed")
UNSCORED = ("excluded", "disputed")
SIDES = ("baseline", "candidate")


def _validate(rows):
    ids, splits = set(), {}
    for row in rows:
        key = row["id"]
        if not isinstance(key, str) or not key.strip() or key in ids:
            raise ValueError("invalid or duplicate pair ID")
        ids.add(key)
        parent = row["parent"]
        if parent is not None and splits.setdefault(parent, row["split"]) != row["split"]:
            raise ValueError("parent crosses splits")
        ref, expected = row["reference"], row["expected"]
        if ref not in (*TRUTH, "indeterminate", None) or expected not in (*DEFINITE, "uncertain", None):
            raise ValueError("unknown reference or policy")
        if expected in DEFINITE and ref is not None and TRUTH.get(ref) != expected:
            raise ValueError("required decision contradicts reference")
        for side in SIDES:
            state, answer = row[side]["state"], row[side]["outcome"]
            if state not in STATES or answer not in (*DEFINITE, "uncertain", "mixed", None):
                raise ValueError("unknown execution state or answer")
            if state != "returned" and answer is not None:
                raise ValueError("answer without a returned observation")


def _answer(observation):
    if observation["state"] != "returned":
        return observation["state"]
    return observation["outcome"] or "empty"


def _rate(numerator, denominator):
    return dict(numerator=numerator, denominator=denominator,
                value=numerator / denominator if denominator else None)


def _measure(rows, side):
    states = Counter(r[side]["state"] for r in rows)
    answers = Counter(_answer(r[side]) for r in rows)
    # Missing and failed runs keep their labels. A returned empty projection
    # and a deliberate transport fault have no decision policy.
    eligible = [r for r in rows if r[side]["state"] not in UNSCORED and r["expected"] is not None]
    matrix = Counter((r["reference"], _answer(r[side])) for r in eligible)
    tp, fn = matrix["present", "found"], matrix["present", "not_found"]
    tn, fp = matrix["absent", "not_found"], matrix["absent", "found"]
    decided = tp + tn + fp + fn
    present = sum(r["reference"] == "present" for r in eligible)
    absent = sum(r["reference"] == "absent" for r in eligible)
    required = [r for r in eligible if r["expected"] in DEFINITE]
    required_decided = sum(_answer(r[side]) in DEFINITE for r in required)
    required_correct = sum(_answer(r[side]) == r["expected"] for r in required)
    pending = Counter(_answer(r[side]) for r in eligible if r["expected"] == "uncertain")
    violations = pending["found"] + pending["not_found"] + pending["mixed"]
    return dict(
        states={state: states[state] for state in STATES},
        mixed=answers["mixed"], abstentions=answers["uncertain"], empty=answers["empty"],
        present=present, absent=absent, tp=tp, tn=tn, fp=fp, fn=fn, decided=decided,
        required_decisions=len(required), required_correct=required_correct,
        required_decided=required_decided, required_abstentions=pending.total(),
        correct_abstentions=pending["uncertain"], abstention_violations=violations,
        rates=dict(
            precision=_rate(tp, tp + fp),
            recall=_rate(tp, present),
            false_positive_rate=_rate(fp, absent),
            decision_coverage=_rate(decided, present + absent),
            decided_accuracy=_rate(tp + tn, decided),
            required_decision_coverage=_rate(required_decided, len(required)),
            required_decision_success=_rate(required_correct, len(required)),
            abstention_violations=_rate(violations, pending.total()),
        ),
    )


def _paired(rows):
    changes = Counter()
    result = dict(gains=0, losses=0, abstention_gains=0, abstention_losses=0)
    for row in rows:
        before, after = (_answer(row[side]) for side in SIDES)
        changes[f"{before}_to_{after}"] += 1
        expected = row["expected"]
        if expected is None or before in UNSCORED or after in UNSCORED:
            continue
        prefix = "abstention_" if expected == "uncertain" else ""
        if before != expected and after == expected:
            result[prefix + "gains"] += 1
        if before == expected and after != expected:
            result[prefix + "losses"] += 1
    return dict(result, changes=dict(sorted(changes.items())))


def _summary(rows):
    parents = {row["parent"] for row in rows if row["parent"] is not None}
    return dict(cases=len(rows), parents=len(parents), paired=_paired(rows),
                **{side: _measure(rows, side) for side in SIDES})


def _groups(rows, key, *rest):
    groups = defaultdict(list)
    for row in rows:
        groups[row[key] if row[key] is not None else "unlabelled"].append(row)
    return {k: _groups(group, *rest) if rest else _summary(group)
            for k, group in sorted(groups.items())}


def compare(rows):
    """Report marginal and joint support without pooling independent suites."""
    rows = list(rows)
    _validate(rows)
    return dict(overall=_summary(rows), splits=_groups(rows, "split"),
                classes=_groups(rows, "reference"), families=_groups(rows, "family"),
                cells=_groups(rows, "split", "family", "reference"))
