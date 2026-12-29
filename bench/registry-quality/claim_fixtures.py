"""Local synthetic records for registry tests."""
import json

from provenance import digest


def evidence(directory, roster, *, kind="validation", observed="2026-12-01", expires="2026-12-31",
             edits=None, content=None):
    validation = kind == "validation"
    record = dict(schema_version=1, kind=kind, date=observed, subjects=roster,
                  reviewer="fixture-reviewer", summary="Reviewed local example",
                  method="independent_review" if validation else "metadata_review",
                  outcome="validated" if validation else "reviewed")
    if validation:
        record["expires"] = expires
    record.update(edits or {})
    payload = json.dumps(record).encode() if content is None else content
    reference = digest(payload)
    (directory / (reference + ".json")).write_bytes(payload)
    claim = dict(date=observed, evidence_sha256=reference)
    if validation:
        claim.update(expires=expires, rule_revision=next(iter(roster.values())))
    return claim
