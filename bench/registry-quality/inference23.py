"""Private paired inference on the stage 09 selection, never on unselected variants."""
from collections import Counter
from random import Random

import design23
import metrics23
from review22 import canonical

DRAWS = 2000
SEED = 2310


def _delta(left, right):
    # Compare the difference to the registered margin without cancellation.
    a, b = left
    c, d = right
    return (c * b - a * d) / (b * d) if b and d else None


def _bootstrap(rows, names):
    """Draw whole paired components. The design selects exactly one row per group."""
    draws = {name: [] for name in names}
    if not names:
        return draws
    # Collapse identical paired contributions *after* sampling, for speed.
    units = []
    for row in rows:
        a, b = (metrics23.contributions(row, side) for side in ("baseline", "candidate"))
        units.append(tuple((*a[name], *b[name]) for name in names))
    units.sort()
    # Keep repeated contributions equiprobable like any other selected group.
    unique = list(dict.fromkeys(units))
    index_by_unit = {u: i for i, u in enumerate(unique)}
    labels = [index_by_unit[u] for u in units]
    rng = Random(SEED)
    for _ in range(DRAWS):
        sample = Counter(rng.choices(labels, k=len(labels)))
        for index, name in enumerate(names):
            a = b = c = d = 0
            for label, weight in sample.items():
                x, y, z, w = unique[label][index]
                a += weight * x
                b += weight * y
                c += weight * z
                d += weight * w
            draws[name].append(_delta((a, b), (c, d)))
    return draws


def _paired(rows, left, right):
    paired = {}
    names = []
    for name in metrics23.RATES:
        a, b = [(s["rates"][name]["numerator"], s["rates"][name]["denominator"])
                for s in (left, right)]
        delta = _delta(a, b)
        reason = None
        if delta is None:
            reason = "undefined"
        elif min(a[1], b[1]) < design23.MIN_CELL:
            reason = "sparse"
        elif any(n == 0 or n == d for n, d in (a, b)):
            reason = "boundary"
        else:
            names.append(name)
        paired[name] = dict(delta=delta, lower=None, upper=None, reason=reason)
    tail = round(DRAWS * (1 - design23.CONFIDENCE) / 2)
    for name, values in _bootstrap(rows, names).items():
        if None in values:
            paired[name]["reason"] = "undefined_resample"
            continue
        values.sort()
        low, high = values[tail - 1], values[-tail]
        if low == high:
            paired[name]["reason"] = "degenerate"
        else:
            paired[name].update(lower=low, upper=high)
    return paired


def _table(rows):
    baseline, candidate = (metrics23.measure(rows, side) for side in ("baseline", "candidate"))
    required = [r for r in rows if r.get("answerable") is False]
    definite = ("found", "not_found")
    violations = dict(
        unknown=sum(type(r.get("answerable")) is not bool for r in rows),
        required=len(required),
        baseline_violations=sum(r["baseline"] in definite for r in required),
        candidate_violations=sum(r["candidate"] in definite for r in required),
        new_violations=sum(r["baseline"] == "uncertain" and r["candidate"] in definite for r in required),
    )
    return dict(groups=len(rows), baseline=baseline, candidate=candidate, required_abstentions=violations,
                paired=_paired(rows, baseline, candidate), transitions=metrics23.transitions(rows))


def _decision(rows, support, overall, strata):
    if any(row[side] in ("missing", "failed") for row in rows for side in ("baseline", "candidate")):
        return "incomplete_pairs", ["missing_or_failed_output", *support["reasons"]]
    if not support["sufficient"]:
        return "insufficient_evidence", support["reasons"]
    if overall["required_abstentions"]["unknown"]:
        return "insufficient_evidence", ["missing_answerability"]
    if all(r["baseline"] == r["candidate"] for r in rows):
        return "tie", ["identical_outcomes"]
    reasons = []
    regression = False
    if overall["required_abstentions"]["new_violations"]:
        reasons.append("new_abstention_violation")
        regression = True
    design = design23.build()
    for scope, table in [("overall", overall), *strata.items()]:
        for metric, endpoint in design["endpoints"].items():
            pair = table["paired"][metric]
            margin = endpoint["margin"] if scope == "overall" else design["stratum_guardrails"][
                metric + "_" + endpoint["bound"]]
            low, high = pair["lower"], pair["upper"]
            if pair["reason"]:
                reasons.append(f"{scope}.{metric}.{pair['reason']}")
            elif endpoint["bound"] == "lower_above" and low <= margin:
                reasons.append(f"{scope}.{metric}.lower_not_above_margin")
                # Missing the recall benefit is not by itself a regression.
                regression |= high < min(0, margin)
            elif endpoint["bound"] == "upper_below" and high >= margin:
                reasons.append(f"{scope}.{metric}.upper_not_below_margin")
                regression |= low > margin
    if regression:
        return "regression", reasons
    return ("inconclusive", reasons) if reasons else ("gain", [])


def analyze(rows, support):
    """Require the frozen support, stratum membership and one vote per component."""
    rows = list(rows)
    frame = design23.population()
    if any(r.get("site") not in frame or r.get("stratum") != frame[r["site"]][1] for r in rows):
        raise ValueError("unknown site or incorrect stratum")
    checked = design23.support(rows)
    if checked["groups"] != len(rows) or canonical(support) != canonical(checked):
        raise ValueError("expected one row per group and exact frozen support")
    overall = _table(rows)
    strata = {s: _table([r for r in rows if r["stratum"] == s]) for s in design23.STRATA}
    status, reasons = _decision(rows, checked, overall, strata)
    return dict(overall=overall, by_stratum=strata, status=status, reasons=reasons,
                gain_proven=status == "gain", confidence=design23.CONFIDENCE,
                method="paired component percentile bootstrap", draws=DRAWS, seed=SEED)
