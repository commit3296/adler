"""Validate private, blinded review metadata. Never publish the returned case map.

A steward assigns stable opaque lineage keys and distributes each sanitized
snapshot and independent reference evidence separately to two reviewers.
Reviewers receive the binding token, not the custody record or predictions.
These checks cannot certify reviewer independence or discover unreported links.
"""
from datetime import date
import hashlib
import json
import re

START = date(2027, 1, 1)
STOP = date(2027, 4, 1)
LINKS = ("site", "source", "contributor", "template", "near_duplicate")
KEYS = {*LINKS, "id", "revision", "snapshot_sha256", "snapshot_date", "split"}
REVIEW = {"labels", "adjudication", "sanitization"}
VOTE = {"reviewer", "binding", "reference", "answerable"}


def _opaque(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def binding(row):
    """Bind independent labels to one case, revision and sanitized snapshot."""
    data = {key: row[key] for key in KEYS | {"sanitization"}}
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _validate(row, prior):
    if not isinstance(row, dict) or set(row) != (KEYS if prior else KEYS | REVIEW):
        raise ValueError("invalid private review envelope")
    if not all(_opaque(row[k]) for k in KEYS - {"site", "split", "snapshot_date"}):
        raise ValueError("invalid opaque review key")
    if not isinstance(row["site"], str) or not re.fullmatch(r"(base|wmn)-[0-9a-f]{24}", row["site"]):
        raise ValueError("invalid site key")
    if row["split"] not in (("development", "public") if prior else ("development", "blind")):
        raise ValueError("invalid partition")
    try:
        day = date.fromisoformat(row["snapshot_date"])
    except (ValueError, TypeError):
        raise ValueError("invalid review date") from None
    allowed = START <= day < STOP if row["split"] == "blind" else day < START
    if row["snapshot_date"] != day.isoformat() or not allowed:
        raise ValueError("outside partition window")


def _groups(rows, prior):
    # Build connected components across all dates, including prior data.
    # The smallest opaque ID gives a stable group regardless of traversal order.
    owners, neighbors, snapshots = {}, {}, set()
    for old, cohort in ((True, prior), (False, rows)):
        for row in cohort:
            _validate(row, old)
            key = row["id"]
            if key in neighbors or row["snapshot_sha256"] in snapshots:
                raise ValueError("duplicate case or snapshot")
            snapshots.add(row["snapshot_sha256"])
            neighbors[key] = set()
            blind = row["split"] == "blind"
            for field in LINKS:
                owner, held = owners.setdefault((field, row[field]), (key, blind))
                if held != blind:
                    raise ValueError("overlap with public or development data")
                if owner != key:
                    neighbors[key].add(owner)
                    neighbors[owner].add(key)
    groups = {}
    for key in sorted(neighbors):
        pending = [key]
        while pending:
            member = pending.pop()
            if member not in groups:
                groups[member] = key
                pending.extend(neighbors[member])
    return groups


def _label(label, token, reviewers, contributors):
    if not isinstance(label, dict) or set(label) != VOTE or label["binding"] != token:
        raise ValueError("unexpected or stale review label")
    reviewer = label["reviewer"]
    if not _opaque(reviewer) or reviewer in reviewers or reviewer in contributors:
        raise ValueError("conflicting reviewer")
    reviewers.add(reviewer)
    reference, answerable = label["reference"], label["answerable"]
    if reference not in ("present", "absent", "indeterminate") or type(answerable) is not bool:
        raise ValueError("invalid truth or answerability")
    return reference, answerable


def _decision(row, contributors):
    impact = row["sanitization"]
    labels, adjudication = row["labels"], row["adjudication"]
    if impact in ("affected", "unknown") and labels == [] and adjudication is None:
        return dict(status="excluded", reason="sanitization_" + impact, reference=None,
                    answerable=None, agreement=None, adjudicated=False)
    if impact != "unchanged" or not isinstance(labels, list) or len(labels) != 2:
        raise ValueError("two reviews of interpretable evidence required")
    token, reviewers = binding(row), set()
    first, second = [_label(label, token, reviewers, contributors) for label in labels]
    agreed = first == second
    if agreed:
        if adjudication is not None:
            raise ValueError("cannot override agreement")
        reference, answerable = first
    elif adjudication is not None:
        reference, answerable = _label(adjudication, token, reviewers, contributors)
    else:
        reason = ("answerability" if first[0] == second[0] else
                  "reference" if first[1] == second[1] else "combined")
        return dict(status="disputed", reason=reason + "_disagreement", reference="disputed",
                    answerable=None, agreement=False, adjudicated=False)
    return dict(status="resolved", reason=None, reference=reference, answerable=answerable,
                agreement=agreed, adjudicated=not agreed)


def assess(rows, *, prior=()):
    """Join only steward-supplied private metadata. Caller verifies consent and eligibility."""
    rows, prior = list(rows), list(prior)
    groups = _groups(rows, prior)
    contributors = {row["contributor"] for row in rows + prior}
    return {r["id"]: dict(group=groups[r["id"]], **_decision(r, contributors)) for r in rows}
