"""Stage 10. Count joined, preselected observations without exposing case IDs.

Roster, component and pairing checks belong upstream. A missing reply must
be explicit, so no row silently drops out of a reference denominator.
"""

SIDES = ("baseline", "candidate")
TRUTH = {"present": "found", "absent": "not_found"}
REFERENCES = (*TRUTH, "indeterminate")
OUTCOMES = ("found", "not_found", "uncertain", "missing", "failed")
RATES = ("precision", "recall", "false_positive_rate", "decision_coverage", "conditional_error")


def _observation(row, side):
    if side not in SIDES or not isinstance(row, dict):
        raise ValueError("invalid observation or build")
    ref, answer = row.get("reference"), row.get(side)
    if ref not in REFERENCES or answer not in OUTCOMES:
        raise ValueError("invalid reference or observation state")
    return ref, answer


def _terms(ref, answer):
    binary = ref in TRUTH
    decided = binary and answer in ("found", "not_found")
    tp = int(ref == "present" and answer == "found")
    fp = int(ref == "absent" and answer == "found")
    fn = int(ref == "present" and answer == "not_found")
    return dict(precision=(tp, tp + fp),
                recall=(tp, int(ref == "present")),
                false_positive_rate=(fp, int(ref == "absent")),
                decision_coverage=(int(decided), int(binary)),
                conditional_error=(fp + fn, int(decided)))


def contributions(row, side):
    """Paired inference uses exactly the same numerator and denominator indicators."""
    return _terms(*_observation(row, side))


def _rate(n, d):
    return dict(numerator=n, denominator=d, value=n / d if d else None)


def measure(rows, side):
    if side not in SIDES:
        raise ValueError("invalid build")
    matrix = {r: dict.fromkeys(OUTCOMES, 0) for r in REFERENCES}
    for row in rows:
        ref, answer = _observation(row, side)
        matrix[ref][answer] += 1

    numerators = dict.fromkeys(RATES, 0)
    denominators = dict.fromkeys(RATES, 0)
    for ref, cells in matrix.items():
        for answer, count in cells.items():
            for name, (n, d) in _terms(ref, answer).items():
                numerators[name] += n * count
                denominators[name] += d * count

    counts = {r: sum(cells.values()) for r, cells in matrix.items()}
    present, absent = matrix["present"], matrix["absent"]
    return dict(total=sum(counts.values()), **counts, matrix=matrix,
                tp=present["found"], tn=absent["not_found"],
                fp=absent["found"], fn=present["not_found"],
                binary=denominators["decision_coverage"], decided=numerators["decision_coverage"],
                missing=sum(c["missing"] for c in matrix.values()),
                failed=sum(c["failed"] for c in matrix.values()),
                abstentions={r: c["uncertain"] for r, c in matrix.items()},
                rates={name: _rate(numerators[name], denominators[name]) for name in RATES})


def transitions(rows):
    """Gains/losses count transitions to/from a correct binary answer.

    The matrix and uncertainty counts cover every reference, including
    indeterminate ones. No correctness is assigned to those observations.
    """
    matrix = {a: dict.fromkeys(OUTCOMES, 0) for a in OUTCOMES}
    changed = gains = losses = into = out = 0
    for row in rows:
        ref, before = _observation(row, "baseline")
        _, after = _observation(row, "candidate")
        matrix[before][after] += 1
        if before != after:
            changed += 1
            into += int(after == "uncertain")
            out += int(before == "uncertain")
            gains += int(after == TRUTH.get(ref))
            losses += int(before == TRUTH.get(ref))
    return dict(changed=changed, gains=gains, losses=losses,
                into_uncertainty=into, out_of_uncertainty=out, matrix=matrix)
