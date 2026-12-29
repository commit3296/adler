"""Aggregate the checked-in registry and dated review without Git, Cargo or network access."""

from collections import Counter

from compare import ROOT
from merge_audit import REVIEW, check, read_json
from metadata import DATA, FILES
from provenance import HERE, LEDGERS, build, digest, encode_ledger, strict_date
from review21 import REVIEW_INTERVAL_DAYS, check_decisions, decisions, memberships, metadata


POLICY = HERE / "review21.json"
CENSUS = ROOT / "docs/evidence/v0.21.0/alpha/registry.json"
CLAIMS = HERE / "provenance_review.json"
DIGESTS = HERE / "input_review.json"


def reconcile(entries, http, reviewed, census, declared):
    """Bind the archived Rust constraint counts to the reviewed policy exceptions."""
    states = {}
    for key in entries:
        actions = reviewed.get(key, [])[2:]
        if "quarantine_constraint" in actions:
            states[key] = "unsupported"
        elif "withhold_example_pending_manual_review" in actions:
            states[key] = "conflict"
        else:
            states[key] = "compiled" if key in declared else "none"
    check_decisions(decisions(entries, http, states), reviewed)
    cohorts = memberships(entries)
    as_of = strict_date(census["as_of"])
    if census["maintenance_interval_days"] != REVIEW_INTERVAL_DAYS:
        raise ValueError("maintenance interval changed")
    for name, keys in cohorts.items():
        row = census["cohorts"][name]
        observed = metadata([entries[k] for k in keys], as_of, HERE / "evidence")
        constraints = row["constraints"]
        if (row["entries"] != len(keys) or row["plaintext_blocked"] != len(keys & http)
                or sum(constraints.values()) != len(keys)
                or constraints != dict(Counter(states[k] for k in keys))
                or any(row[k] != v for k, v in observed.items())):
            raise ValueError(f"{name} review disagrees with ledger")
    return cohorts["default"]


def metric(label, value, unit="entries"):
    if value == 1:
        unit = {"entries": "entry", "rows": "row"}.get(unit, unit)
    return {"label": label, "value": value, "unit": unit}


def sections():
    # Recreate current ledgers and merge decisions. The historical ID migration
    # and Rust runtime checks run separately in CI and need a full checkout.
    census = read_json(CENSUS)
    as_of = strict_date(census["as_of"])
    inputs = {f: read_json(DATA / f) for f in FILES}
    if {f: digest((DATA / f).read_bytes()) for f in FILES} != read_json(DIGESTS):
        raise ValueError("unreviewed registry inputs")
    claims = read_json(CLAIMS)
    ledgers, audit = build(inputs, claims, as_of, HERE / "evidence")
    check(audit, read_json(REVIEW))
    if audit["dispositions"] != census["dispositions"]:
        raise ValueError("reviewed dispositions changed")
    entries, http, declared = {}, set(), set()
    paths = {DIGESTS, REVIEW, CLAIMS, POLICY, CENSUS}
    for filename, rows in ledgers.items():
        engines = inputs[filename].get("engines", {})
        path = DATA / LEDGERS[filename]
        if encode_ledger(filename, rows) != path.read_bytes():
            raise ValueError("ledger bytes changed")
        paths.update((path, DATA / filename))
        for site, entry in zip(inputs[filename]["sites"], rows, strict=True):
            entries[entry["id"]] = entry
            engine = engines.get(site.get("engine"), {})
            if site.get("regex_check") is not None or engine.get("regex_check") is not None:
                declared.add(entry["id"])
            if site["url"].startswith("http://"):
                http.add(entry["id"])
    for field in ("maintenance", "validation"):
        paths.update(HERE / "evidence" / (claim["evidence_sha256"] + ".json")
                     for claim in claims[field].values())
    sources = sorted(p.relative_to(ROOT).as_posix() for p in paths)
    reviewed = read_json(POLICY)
    default = reconcile(entries, http, reviewed, census, declared)
    unsupported = {k for k in default if "quarantine_constraint" in reviewed.get(k, [])[2:]}
    blocked = default & (http | unsupported)
    revisions = {entry["rule_revision"] for entry in entries.values()}
    policies = {entries[k]["rule_revision"] for k in reviewed}
    validated = {entries[k]["rule_revision"] for k in claims["validation"]}
    fresh = audit["freshness"]
    raw, listed = audit["raw"], audit["listed"]
    return {
        "registry": {
            "title": "Registry membership", "denominator": len(entries), "unit": "input rows",
            "sources": sources,
            "metrics": {
                "overlaps": metric("Overlapping input rows", sum(audit["overlaps"].values()), "rows"),
                "disabled": metric("Disabled after merging", audit["disabled"]),
                "enabled": metric("Enabled including restricted", audit["enabled"]["entries"]),
                "restricted": metric("Restricted", audit["dispositions"]["restricted"]),
                "default": metric("Default list", len(default)),
                "missing_attribution": metric("Inputs without upstream attribution", raw["source_tag_missing"], "rows"),
                "missing_tags": metric("Inputs without any tags", raw["tags_missing"], "rows"),
                "default_missing_attribution": metric("Default without upstream attribution", listed["source_tag_missing"]),
                "default_missing_tags": metric("Default without any tags", listed["tags_missing"]),
                "plaintext": metric("Default with plaintext templates", len(default & http)),
                "unsupported": metric("Default with unsupported constraints", len(unsupported)),
                "both": metric("Default with both restrictions", len(http & unsupported)),
                "blocked": metric("Default blocked by either policy", len(blocked)),
                "eligible_ceiling": metric("At most eligible before input checks", len(default - blocked)),
            },
            "notes": [
                "The default list excludes restricted entries. Availability on public sites is unknown.",
                "Entries without any tags also lack attribution. The two gaps overlap.",
            ],
        },
        "validation": {
            "title": "Rule validation", "denominator": len(entries), "unit": "input rows",
            "sources": sources,
            "metrics": {
                "distinct_revisions": metric("Distinct rule revisions", len(revisions), "revisions"),
                "reviewed_revisions": metric("Distinct revisions with policy decisions", len(policies), "revisions"),
                "validated_revisions": metric("Distinct revisions with dated validation", len(validated), "revisions"),
                "current": metric("Current validation", fresh["current"], "rows"),
                "expired": metric("Expired validation", fresh["expired"], "rows"),
                "unknown": metric("Unknown validation date", fresh["unknown"], "rows"),
                "default_unknown": metric("Default with unknown validation date",
                                          census["cohorts"]["default"]["validation"]["unknown"]),
                "unknown_maintenance": metric("Unknown maintenance date",
                                              census["cohorts"]["raw"]["maintenance"]["unknown"], "rows"),
                "conflicts": metric("Constraints rejecting all declared positive examples",
                                    census["cohorts"]["raw"]["constraints"]["conflict"], "rows"),
            },
            "notes": [
                f"Review date {as_of.isoformat()}. Policy decisions and maintenance dates do not validate a rule.",
                "Conflicting examples await manual review. Declared examples are not independent labels.",
            ],
        },
    }
