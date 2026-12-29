"""Public catalog counts for stage 11. Never copy a row or an ID into the report."""
from datetime import date

import baseline23
import filters22
import metadata23
import pilot23
import review21
from merge_audit import read_json
from review22 import canonical
from snapshot import digest

EVIDENCE = baseline23.OUT.parent
RECEIPTS = (baseline23.RECEIPT, EVIDENCE / "stage04/metadata.json", EVIDENCE / "stage05/metadata.json",
            pilot23.RECEIPT, EVIDENCE / "stage07/parity.json")
PARITY_SHA256 = "ac00807fe7498cf305e671261cfa9cf439b4672b6c09058a388d708c72a54b93"


def _metadata(ledger, origins, topics, pilot):
    scopes = pilot["after"]
    applied = len(pilot["pilot"])
    if (origins["review_date"] != topics["review_date"] or pilot["reviewed"] != origins["review_date"]
            or origins["shipping_blanks"] != pilot["shipped_unknown"]["raw"]["before"]
            or origins["unresolved"] - applied != pilot["reviewed_origin_gaps"]
            or origins["distinct_open"] != sum(s["delta"]["before"] for s in scopes.values())):
        raise ValueError("inconsistent attribution review")
    result = dict(applied=applied, awaiting_maintainer=origins["awaiting_maintainer"],
                  full_closures=sum(s["delta"]["closed"] for s in scopes.values()),
                  rule_changes=pilot["rule_revisions_changed"], selection_changes=pilot["filter_memberships_changed"])
    for name, key, population in (("raw", "raw", "raw"), ("default", "default", "combined"),
                                  ("ceiling", "remaining", "ceiling")):
        tags = topics["populations"][key]
        blanks = pilot["shipped_unknown"][name]
        if tags["rows"] != ledger[population] or blanks["before"] - blanks["after"] != applied:
            raise ValueError("incorrect population or correction count")
        entry = dict(rows=tags["rows"], unknown_before=blanks["before"], unknown_after=blanks["after"],
                     without_non_source=tags["without_non_source"], without_topic=tags["without_topic"])
        # The review queue is split at the ceiling. Its outside partition includes
        # hidden rows, so it cannot supply a default-only review denominator.
        if name != "default":
            groups = list(scopes.values()) if name == "raw" else [scopes["ceiling"]]
            dual = sum(len(g["remaining"]["dual"]) for g in groups)
            unresolved = dual + sum(len(g["remaining"]["origin_only"]) for g in groups)
            pending = sum(g["delta"]["after"] for g in groups)
            if pending != unresolved + entry["without_non_source"] - dual:
                raise ValueError("open metadata counts do not reconcile")
            entry.update(dual=dual, unresolved_origin=unresolved, open=pending)
        result[name] = entry
    if (result["raw"]["open"] != pilot["open_ids"]
            or result["raw"]["unresolved_origin"] != pilot["reviewed_origin_gaps"]):
        raise ValueError("missing review cases")
    return result


def _scope(records, baseline, topics, parity):
    selections = dict(baseline23.cases(records))
    ceiling = baseline23.baseline_population().keys()
    ranked = selections["--top", "500"]
    if (len(ranked) != topics["default_ranked"]
            or any(selections["--top", k] != ranked for k in ("50", "100"))
            or len(selections) != len(baseline["selections"])):
        raise ValueError("rank or selection denominator changed")
    for name, keys in (("combined", selections[()]), ("base", selections[("--no-wmn",)])):
        cuts = [keys & ids for flags, ids in selections.items() if flags[:1] == ("--tag",)]
        blocked = sum(1 for cut in cuts if cut and not cut & ceiling)
        if (len(keys & ranked) != parity[name]["plateau"]
                or blocked != parity[name]["states"]["all_blocked"]):
            raise ValueError("coverage differs from client parity")
    base = selections[("--no-wmn",)]
    return dict(ranked=len(ranked), unranked=len(selections[()] - ranked),
                ranked_ceiling=len(ranked & ceiling), blocked_tag_filters=parity["combined"]["states"]["all_blocked"],
                selection_checks=len(selections), custom_lineage=baseline["scopes"]["custom"]["lineage"],
                base_blocked=len(base - ceiling), base_ceiling=len(base & ceiling),
                base_ranked=len(base & ranked), base_ranked_ceiling=len(base & ranked & ceiling))


def build():
    baseline, origins, topics, pilot, parity = map(read_json, RECEIPTS)
    # report() also rebuilds and verifies the complete stage 01 membership
    # against pinned Git inputs, including revisions and the immutable overlay.
    if (digest(RECEIPTS[-1]) != PARITY_SHA256
            or canonical(pilot23.report()) != canonical(pilot)
            or canonical(metadata23.receipts()) != canonical(dict(stage04=origins, stage05=topics))):
        raise ValueError("unverified catalog evidence")
    records = filters22.inventory()
    dates = review21.metadata([r for r, _ in records.values()], date.fromisoformat(pilot["reviewed"]),
                              review21.HERE / "evidence")
    ledger = {key: baseline["scopes"][key]["count"] for key in
              ("combined", "base", "disabled", "restricted", "overlap", "blocked", "ceiling")}
    ledger.update(raw=len(records), validation_unknown=dates["validation"]["unknown"])
    if (sum(ledger[k] for k in ("combined", "disabled", "restricted", "overlap")) != ledger["raw"]
            or ledger["blocked"] + ledger["ceiling"] != ledger["combined"]
            or sum(dates["validation"].values()) != ledger["raw"]):
        raise ValueError("catalog partitions do not reconcile")
    return dict(ledger=ledger, metadata=_metadata(ledger, origins, topics, pilot),
                scope=_scope(records, baseline, topics, parity))
