"""Stage 10 policy checks on joined offline observations. No adapter calls."""
from collections import Counter

import cohort06
import historical22
import invariants
import paired22
import parents22
import variants22

COUNTS = dict(votes=12, invariants=18, response_controls=30, saved_projections=220,
              primary=120, saved=1080, accounting=120)


def changes(suites):
    """Bind review to the exact matched changes including IDs, policy and both sides."""
    result = {}
    for name, rows in suites.items():
        altered = [r for r in rows if r["baseline"] != r["candidate"]]
        if altered:
            altered.sort(key=lambda r: r["id"])
            result[name] = dict(count=len(altered), sha256=cohort06.sha256([name, altered]))
    return result


def _roster():
    """Reconstruct policy from inputs independently of both observation streams."""
    primary = parents22.primary()
    sources = dict(response_controls=cohort06.controls(), saved_projections=cohort06.load_cases(),
                   primary=primary, **variants22.build(primary))
    result = {
        name: {r["id"]: (r.get("source_group", r.get("parent")), r["split"], r["family"],
                         r["reference"], r["expected"]) for r in rows}
        for name, rows in sources.items()
    }
    result["invariants"] = {
        r["id"]: (r["id"], "historical", "saved" if "checks" in r else
                  "rust" if "rust" in r else "metadata", None, None)
        for r in invariants.read_manifest()["cases"]
    }
    result["votes"] = {}
    for vote in historical22.vote_contract()["cases"]:
        key = vote["id"]
        expected = "uncertain" if key in historical22.ABSTAIN else vote["expected"]
        result["votes"][key] = (historical22.SAME_INPUT.get(key, key), "historical",
                                "votes", key.split("-")[0], expected)
    return result


def _check_suite(name, rows, roster):
    if len(rows) != COUNTS[name] or {r["id"] for r in rows} != roster.keys():
        return [f"{name} roster mismatch"]
    problems = Counter()
    for row in rows:
        meta = row["parent"], row["split"], row["family"], row["reference"], row["expected"]
        if meta != roster[row["id"]]:
            problems["metadata mismatch"] += 1
            continue
        # The intentional fault injection is a distinct suite. A missing saved
        # row, conversely, must return an empty projection from both builds.
        state = "missing" if name == "accounting" else "returned"
        expected = row["expected"]
        if name == "votes":
            # Preserve the two known wrong historical votes as well as the
            # four ambiguous inputs. Never credit these errors as decisions won.
            expected = {"present-04": "not_found", "absent-04": "found"}.get(row["id"], expected)
        for side in ("baseline", "candidate"):
            obs = row[side]
            if set(obs) != {"state", "outcome"} or obs["outcome"] not in (
                    *paired22.DEFINITE, "uncertain", "mixed", None):
                problems[f"{side} invalid observation"] += 1
            elif obs["state"] != state:
                problems[f"{side} unexpected state"] += 1
            elif (obs["outcome"] is None) != (expected is None):
                problems[f"{side} unexpected empty or extra output"] += 1
            elif side == "candidate" or name in ("votes", "invariants", "accounting"):
                if obs["outcome"] != expected:
                    problems[f"{side} policy mismatch"] += 1
    return [f"{name} {reason} ({n})" for reason, n in sorted(problems.items())]


def _accuracy(rows, violations):
    # Only independent primary observations contribute. A repaired saved
    # projection or a correctly detected missing reply cannot create a gain.
    tables = paired22.compare(rows)
    paired = tables["overall"]["paired"]
    gains, losses = paired["gains"], paired["losses"]
    reasons = ["inspected synthetic inputs"]
    cells = [cell for split in tables["cells"].values()
             for family in split.values() for cell in family.values()]
    if gains <= losses:
        reasons.append("no net gain in correct required decisions")
    if losses:
        reasons.append("lost correct required decisions")
    if any(c["candidate"]["required_decided"] < c["baseline"]["required_decided"]
           for c in cells):
        reasons.append("required decision coverage dropped in a supported cell")
    for metric in ("fp", "fn", "abstention_violations"):
        if any(c["candidate"][metric] > c["baseline"][metric] for c in cells):
            reasons.append(f"{metric} increased in a supported cell")
    if violations:
        reasons.append("release checks failed")
    # The frozen set is public. Even positive net changes on these cases
    # cannot satisfy the independently reviewed unseen-input requirement.
    return dict(status="unproven", reasons=reasons, gains=gains, losses=losses)


def evaluate(suites, reviewed=()):
    """Require exact support and per-case success before considering change review."""
    roster = _roster()
    violations = []
    if suites.keys() != COUNTS.keys():
        violations.append("suite roster mismatch")
    for name in COUNTS:
        violations.extend(_check_suite(name, suites.get(name, []), roster[name]))
    changed = changes(suites)
    required = sorted(record["sha256"] for record in changed.values())
    if sorted(reviewed) != required:
        violations.append("unreviewed changes or stale approval")
    return dict(release=not violations, violations=violations, changes=changed,
                accuracy=_accuracy(suites.get("primary", []), violations))
