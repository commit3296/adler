"""Stage 09 saved-history and reply accounting controls, never independent trials."""
from cohort06 import sha256


def _child(primary, variant, fixture, expected, reason=None, issue=None, state="returned"):
    return dict(id=sha256([primary["id"], variant]), primary_id=primary["id"],
                parent=primary["parent"], split=primary["split"], family=primary["family"],
                reference=primary["reference"], variant=variant, fixture=fixture,
                fixture_sha256=sha256(fixture), expected=expected, expected_reason=reason,
                expected_issue=issue, expected_state=state)


def _saved(primary):
    """Expected read-time decisions come from the integrity contract, before any run."""
    source = primary["fixture"]

    def row(kind, reason=None):
        outcome = dict(site=primary["parent"], url=source["final_url"], kind=kind,
                       elapsed_ms=1, evidence=[])
        if reason is not None:
            outcome["reason"] = reason
        return outcome

    def case(name, rows, expected, reason=None, issue=None):
        # One planned site even if the saved array lost a row or has extra copies.
        counts = {kind: sum(r["kind"] == kind for r in rows)
                  for kind in ("found", "not_found", "uncertain")}
        scan = dict(scan_id="case", created_at_ms=1798416000000, schema_version=5,
                    username=source["username"], site_count=1, elapsed_ms=1,
                    outcomes=rows, summary=counts)
        return _child(primary, name, scan, expected, reason, issue)

    kind = primary["expected"]
    reason = "inconclusive_evidence" if kind == "uncertain" else None
    yield case("intact", [row(kind, reason)], kind, reason)
    yield case("duplicate", [row(kind, reason), row(kind, reason)], kind, reason, "duplicate")
    invalid = "invalid_saved_outcome"
    yield case("conflict", [row("found"), row("not_found")], "uncertain", invalid, "conflict")
    yield case("conflict_reversed", [row("not_found"), row("found")],
               "uncertain", invalid, "conflict")
    for definite in ("found", "not_found"):
        yield case(f"{definite}_with_reason", [row(definite, "deadline")],
                   "uncertain", invalid, "invalid_reason")
    yield case("explicit_uncertainty", [row("uncertain", "deadline")], "uncertain", "deadline")
    yield case("missing_reason", [row("uncertain")], "uncertain", invalid, "invalid_reason")
    yield case("missing_row", [], None)


def build(primaries):
    saved, accounting = [], []
    seen, splits = set(), {}
    for primary in primaries:
        if primary["id"] in seen:
            raise ValueError("duplicate primary id")
        seen.add(primary["id"])
        if splits.setdefault(primary["parent"], primary["split"]) != primary["split"]:
            raise ValueError("parent spans splits")
        siblings = list(_saved(primary))
        saved.extend(siblings)
        # Dropping a reply is a harness fault, distinct from returning an empty scan.
        intact = siblings[0]
        fault = dict(drop_reply_for=intact["id"], source_sha256=intact["fixture_sha256"])
        accounting.append(_child(primary, "missing_output", fault, None, state="missing"))
    return dict(saved=saved, accounting=accounting)
