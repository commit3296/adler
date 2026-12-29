"""Reconcile policy exceptions and disabled-name overlaps without querying sites."""
import argparse
from datetime import date
import json

from compare import ROOT
from merge_audit import fingerprint, read_json
from provenance import DATA, FILES, HERE, LEDGERS
from review21 import check_decisions, decisions, memberships, native_review

RECEIPT = HERE / "policy22.json"
AS_OF = date(2026, 12, 29)
# Review routing follows the repository default. This is not a sign-off.
OWNER = "@commit3296"


def disabled_inputs():
    # A supplementary ledger's overlap disposition supersedes its raw disabled flag.
    disabled = set()
    for filename in FILES:
        sites = read_json(DATA / filename)["sites"]
        ledger = read_json(DATA / LEDGERS[filename])["rows"]
        for site, row in zip(sites, ledger, strict=True):
            if site["name"] != row["name"]:
                raise ValueError("unmatched input and ledger row")
            if site.get("disabled"):
                disabled.add(row["id"])
    return disabled


def shadows(entries, disabled):
    """Keep all winners when a disabled name and an enabled URL both match."""
    by_name = {row["name"].lower(): key for key, row in entries.items() if key.startswith("base-")}
    pairs = {}
    for key, row in entries.items():
        if not key.startswith("wmn-") or key in disabled:
            continue
        match = by_name.get(row["name"].lower())
        if match not in disabled:
            continue
        winners = row.get("winner_ids", [])
        if (entries[match]["disposition"] != "disabled" or match not in winners
                or row["disposition"] not in {"overlap_name_only", "overlap_both"}
                or len(set(winners)) != len(winners) or not set(winners) <= entries.keys()):
            raise ValueError("disabled-name shadow lost a reviewed overlap")
        pairs[key] = {
            "action": "retain_excluded_overlap", "overlap": row["disposition"],
            "revision": row["rule_revision"], "restricted": row["restricted"],
            "disabled_id": match, "canonical_id": entries[match].get("canonical_id"),
            "winners": {k: [entries[k]["rule_revision"], entries[k]["disposition"],
                            entries[k]["restricted"]] for k in winners},
        }
    return pairs


def classify(entries, http, states, disabled):
    if (set(entries) != set(states) or not http <= entries.keys() or not disabled <= entries.keys()
            or set(states.values()) - {"none", "compiled", "unsupported", "conflict"}):
        raise ValueError("policy inputs do not reconcile")
    default = memberships(entries)["default"]
    plaintext = default & http
    unsupported = {k for k, state in states.items() if state == "unsupported"}
    conflict = {k for k, state in states.items() if state == "conflict"}
    blocked = plaintext | (default & unsupported)
    actions = decisions(entries, http, states)
    check_decisions(actions, read_json(HERE / "review21.json"))
    exceptions = {
        key: {"owner": OWNER, "state": states[key], "revision": entries[key]["rule_revision"],
              "actions": actions[key][2:]}
        for key in unsupported | conflict
    }
    pairs = shadows(entries, disabled)
    totals = {
        "listed": len(default), "plaintext": len(plaintext),
        "unsupported": len(default & unsupported), "both_blocks": len(plaintext & unsupported),
        "blocked": len(blocked), "eligible_ceiling": len(default - blocked),
        "examples_withheld": len(conflict), "overlaps": sum(
            row["disposition"].startswith("overlap_") for row in entries.values()),
        "shadowed": len(pairs), "shadowed_name_only": sum(
            row["overlap"] == "overlap_name_only" for row in pairs.values()),
        "shadowed_both": sum(row["overlap"] == "overlap_both" for row in pairs.values()),
        "shadowed_restricted": sum(row["restricted"] for row in pairs.values()),
        "shadowed_with_canonical": sum(row["canonical_id"] is not None for row in pairs.values()),
    }
    return dict(blocked=blocked, exceptions=exceptions, shadows=pairs, totals=totals)


def receipt(result):
    return dict(schema_version=1, as_of=AS_OF.isoformat(), blocked_sha256=fingerprint(result["blocked"]),
                exceptions=result["exceptions"], shadows=result["shadows"], totals=result["totals"])


def review(entries, http, states):
    """Use the exact rows from review21.native_review. Fail even on same-count substitutions."""
    owners = (ROOT / ".github/CODEOWNERS").read_text(encoding="utf-8").splitlines()
    if f"* {OWNER}" not in owners:
        raise ValueError("review repository ownership before routing policy exceptions")
    result = classify(entries, http, states, disabled_inputs())
    if json.dumps(receipt(result), sort_keys=True) != json.dumps(read_json(RECEIPT), sort_keys=True):
        raise ValueError("policy exceptions, blocked IDs or overlap review changed")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    _, rows, plaintext_ids, constraints = native_review(AS_OF)
    print(json.dumps(review(rows, plaintext_ids, constraints)["totals"], indent=2, sort_keys=True))
