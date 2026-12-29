"""Offline v0.22 registry sections. Publish counts only, never row identities."""
import batches22
import catalog09
import filters22
import policy22
import review21
import review22
import tags22
from catalog09 import metric
from compare import ROOT
from merge_audit import fingerprint, read_json
from provenance import DATA, FILES, HERE
from review22 import canonical

PARITY = batches22.EVIDENCE / "stage07/parity.json"
AS_OF = policy22.AS_OF


def inventory():
    entries, http = review21.inputs()
    reviewed = read_json(catalog09.POLICY)
    states, sparse, records = {}, set(), {}
    for filename in FILES:
        engines = read_json(DATA / filename).get("engines", {})
        for key, (site, row) in tags22.paired(filename).items():
            records[key] = row, set(site.get("tags", []))
            if not tags22.descriptive(site):
                sparse.add(key)
            actions = reviewed.get(key, [])[2:]
            if "quarantine_constraint" in actions:
                states[key] = "unsupported"
            elif "withhold_example_pending_manual_review" in actions:
                states[key] = "conflict"
            else:
                engine = engines.get(site.get("engine"), {})
                declared = site.get("regex_check") is not None or engine.get("regex_check") is not None
                states[key] = "compiled" if declared else "none"
    census = read_json(catalog09.CENSUS)
    receipt = review22.receipt(census, entries, http, states)
    if canonical(receipt) != canonical(read_json(review22.RECEIPT)):
        raise ValueError("native census receipt changed")
    policy = policy22.review(entries, http, states)
    batches = read_json(batches22.RECEIPT)
    selections = [(flags, fingerprint(keys)) for flags, keys in filters22.selections(records)]
    if (batches["as_of"] != AS_OF.isoformat() or batches["source"] != filters22.BASE
            or canonical(batches["policy"]) != canonical(policy["totals"])
            or batches["filters"] != dict(cases=len(selections), selection_sha256=fingerprint(selections))):
        raise ValueError("registry review date, source, policy or selection changed")
    return entries, http, states, sparse, batches["review"]


def backlog(entries, sparse, review, sources):
    missing = {k for k, row in entries.items() if row["upstream"] is None}
    union = len(missing | sparse)
    both = len(missing & sparse)
    imports = review["confirmed_local_imports"]
    unresolved = review["unconfirmed_imports"]
    categories = sum(group["after"] for group in review["categories"].values())
    if (review["raw_missing_upstream"] != len(missing) or review["raw_missing_category"] != len(sparse)
            or review["unique_ids"] != union or review["both"] != both
            or imports + unresolved != len(missing) or categories != len(sparse)
            or not 0 <= review["confirmed_without_categories"] <= min(both, imports)):
        raise ValueError("metadata review cohorts differ from the bundled ledger")
    return dict(suite="metadata-review-v1", title="Metadata review backlog",
                denominator=union, unit="distinct input rows", sources=sources,
                metrics={
                    "missing_source": metric("Missing source labels", len(missing), "rows"),
                    "missing_non_source_tag": metric("No tag beyond attribution", len(sparse), "rows"),
                    "both": metric("In both review lists", both, "rows"),
                    "confirmed_imports": metric("Imports traced in local history", imports, "rows"),
                    "unresolved_source": metric("Source still unresolved after review", unresolved, "rows"),
                    "unresolved_tags": metric("Tag still unresolved after review", categories, "rows"),
                    "open": metric("At least one unresolved question",
                                   union - imports + review["confirmed_without_categories"], "rows"),
                },
                notes=[
                    "The import review left the shipped labels unchanged. A traced import does not validate a rule.",
                    "Nine traced imports still lack a non-source tag. Count each open row once.",
                ])


def sections():
    # The original audit rebuilds ledger bytes and reconciles the historical native census.
    result = catalog09.sections()
    entries, http, states, sparse, review = inventory()
    groups = review21.memberships(entries)
    sources = sorted(result["registry"]["sources"] + [
        path.relative_to(ROOT).as_posix() for path in
        (review22.RECEIPT, policy22.RECEIPT, batches22.RECEIPT, ROOT / ".github/CODEOWNERS")
    ])
    registry = result["registry"]
    registry.update(suite="registry-membership-v2", sources=sources)
    registry["metrics"]["canonical"] = metric("Canonical links", sum(
        bool(row.get("canonical_id")) for row in entries.values()), "links")
    validation = result["validation"]
    validation.update(suite="dated-rule-evidence-v2", sources=sources)
    dated = {name: review21.metadata([entries[k] for k in keys], AS_OF, HERE / "evidence")
             for name, keys in groups.items()}
    metrics = validation["metrics"]
    for key, count in dated["raw"]["validation"].items():
        metrics[key]["value"] = count
    metrics["default_unknown"]["value"] = dated["default"]["validation"]["unknown"]
    metrics["unknown_maintenance"]["value"] = dated["raw"]["maintenance"]["unknown"]
    validation["notes"] = [
        f"Evidence reviewed on {AS_OF.isoformat()}. Validation expires on its stated expiry date.",
        "Unknown dates count separately. Policy decisions and maintenance dates do not validate a rule.",
    ]
    result["backlog"] = backlog(entries, sparse, review, sources)
    parity = read_json(PARITY)
    if canonical(parity) != canonical(dict(coverage_cases=12, private_cases=6, public_fields=6,
                                            old_interpretation_rejected=True, replay_exact=True, report_schema=6)):
        raise ValueError("scope comparison changed")
    unsupported = {k for k, state in states.items() if state == "unsupported"}
    counts = {}
    for group, label in (("default", "Combined"), ("base_default", "Base")):
        keys = groups[group]
        for key, title, count in [
            ("listed", "listed", len(keys)),
            ("plaintext", "plaintext HTTP", len(keys & http)),
            ("unsupported", "unsupported constraints", len(keys & unsupported)),
            ("both", "both blocks", len(keys & http & unsupported)),
            ("blocked", "distinct policy blocks", len(keys & (http | unsupported))),
            ("eligible", "eligibility ceiling", len(keys - http - unsupported)),
            ("missing_source", "unknown upstream", dated[group]["missing_attribution"]),
            ("missing_tags", "no tag beyond attribution", len(keys & sparse)),
            ("unknown", "unknown validation date", dated[group]["validation"]["unknown"]),
        ]:
            counts[f"{group}_{key}"] = metric(f"{label} · {title}", count)
    result["scope"] = dict(
        suite="catalog-scope-v1", title="Default selection by client",
        denominator=len(groups["default"]), unit="combined entries", metrics=counts,
        sources=[*sources, PARITY.relative_to(ROOT).as_posix(), "scripts/audit_scope22.py"],
        notes=[
            "CLI and Web default to the combined catalog. MCP uses the base catalog.",
            "One entry has both blocks. Subtract it once. Input checks can reduce the ceiling further.",
            "Incomplete example with 100 selected sites and one completed result. The other 99 have no returned verdict.",
        ])
    return result
