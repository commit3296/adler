"""Stage 08 offline regression contract for the historical votes-v1 suite."""
from collections import defaultdict
import json
from pathlib import Path

from cohort06 import sha256
from compare import ROOT, unique_keys
from snapshot import SUITE, digest

POLICY = Path(__file__).with_suffix(".json")
LOCK = "af415f775633a76c59493c8dd6be55c31cda9111bd8bf347f580b8906ee1a3e0"
PAIRS = ROOT / "docs/evidence/v0.22.0/stage10/pairs.json"
AMBIGUITY = "ambiguity_control"


def _frozen():
    # The ordered arrays are transcribed from CASES in the pinned Rust suite.
    if digest(POLICY) != LOCK:
        raise ValueError("candidate policy changed")
    policy = json.loads(POLICY.read_bytes(), object_pairs_hook=unique_keys)
    if digest(ROOT / SUITE) != policy["suite_sha256"] or digest(PAIRS) != policy["pairs_sha256"]:
        raise ValueError("stale historical vote binding")
    votes = json.loads(PAIRS.read_bytes(), object_pairs_hook=unique_keys)["votes"]
    return policy, votes


def _groups(policy, votes):
    """Derive identity from observations alone, before considering any label."""
    groups = defaultdict(list)
    for row in votes:
        groups[tuple(policy["inputs"][row["id"]])].append(row)
    targets = {}
    for rows in groups.values():
        key = rows[0]["parent"]
        if any(row["parent"] != key or row["baseline"] != rows[0]["baseline"] for row in rows):
            raise ValueError("historical grouping disagrees with observations")
        conflict = len({r["reference"] for r in rows}) > 1
        targets[key] = AMBIGUITY if conflict else rows[0]["expected"]
    if targets != policy["targets"] or len(targets) != len(groups):
        raise ValueError("contradictory or stale group targets")
    return groups


def evaluate(votes, reviewed=()):
    """Score one decision per ordered array. Only the candidate output may vary."""
    policy, archived = _frozen()
    groups = _groups(policy, archived)
    violations, changes = [], {}
    summary = dict(groups=len(groups), ambiguous=0, scored=0, gains=0, losses=0,
                   changes=changes, violations=violations)
    original = {row["id"]: row for row in archived}
    outcomes = {}
    for row in votes:
        key = row.get("id") if isinstance(row, dict) else None
        if not isinstance(key, str) or key not in original or key in outcomes:
            violations.append("unknown or duplicate vote")
            return summary
        output = row.get("candidate")
        if (row != {**original[key], "candidate": output} or not isinstance(output, dict)
                or output != {"state": "returned", "outcome": output.get("outcome")}
                or output["outcome"] not in ("found", "not_found", "uncertain")):
            violations.append(f"{key}: changed contract or invalid output")
            return summary
        outcomes[key] = output["outcome"]
    if outcomes.keys() != original.keys():
        violations.append("missing votes")
        return summary

    for inputs, rows in groups.items():
        key = rows[0]["parent"]
        target = policy["targets"][key]
        before = rows[0]["baseline"]["outcome"]
        decisions = {outcomes[row["id"]] for row in rows}
        if len(decisions) != 1:
            violations.append(f"{key}: contradictory decisions for identical observations")
            continue
        after = decisions.pop()
        if before != after:
            changes[key] = sha256([LOCK, inputs, key, target, before, after])
        if target == AMBIGUITY:
            # Preserve historical behavior or move to uncertainty. Never reward
            # picking one of the incompatible references over the other.
            summary["ambiguous"] += 1
            if after not in (before, "uncertain"):
                violations.append(f"{key}: new definite decision on ambiguous input")
            continue
        summary["scored"] += 1
        if before != after:
            if after == target:
                summary["gains"] += 1
            else:
                summary["losses"] += int(before == target)
                violations.append(f"{key}: changed decision misses target")
    receipts = list(reviewed)
    if any(not isinstance(item, str) for item in receipts) or sorted(receipts) != sorted(changes.values()):
        violations.append("missing, stale or duplicate vote review")
    return summary


def check():
    """Exercise the gate on an archived copy. No actual candidate is approved here."""
    policy, votes = _frozen()
    baseline = evaluate(votes)
    if baseline["violations"] or baseline["changes"]:
        raise ValueError("unexpected archived vote drift")
    rows = {r["id"]: r for r in votes}
    rows["present-04"]["candidate"]["outcome"] = "found"
    pending = evaluate(votes)
    if not pending["violations"] or list(pending["changes"]) != ["present-04"]:
        raise ValueError("unreviewed vote change accepted or missing")
    corrected = evaluate(votes, pending["changes"].values())
    if corrected["violations"] or corrected["gains"] != 1:
        raise ValueError("reviewed unambiguous correction blocked")
    rows["absent-04"]["candidate"]["outcome"] = "not_found"
    if not evaluate(votes, pending["changes"].values())["violations"]:
        raise ValueError("contradictory decisions accepted")
    return dict(policy=policy["policy"], policy_sha256=LOCK, archived=baseline,
                unreviewed_rejected=True, approved_correction_passed=True,
                contradictory_decisions_rejected=True)
