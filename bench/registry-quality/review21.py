"""Dated, offline policy review. Preserve historical metadata and release receipts."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json

from audit21_catalog import rust_report
from provenance import DATA, FILES, HERE, LEDGERS, read_json, run, strict_date, validate_claim

# This is a maintenance reminder only. Validation carries its own expiry.
REVIEW_INTERVAL_DAYS = 365


def memberships(entries):
    default = {key for key, row in entries.items() if row["disposition"] == "default"}
    restricted = {key for key, row in entries.items() if row["disposition"] == "restricted"}
    return {"raw": set(entries), "default": default, "enabled": default | restricted,
            "base_default": {key for key in default if key.startswith("base-")}}


def reconcile(entries, output):
    expected = memberships(entries)
    seen = {name: set() for name in expected}
    states = {}
    for line in output.splitlines():
        cohort, key, value = line.split()
        if cohort not in seen or key not in expected[cohort] or key in seen[cohort]:
            raise ValueError("unexpected membership or duplicate ID")
        seen[cohort].add(key)
        if cohort == "raw":
            if value not in {"none", "compiled", "conflict", "unsupported"}:
                raise ValueError("missing constraint decision")
            states[key] = value
        elif value != entries[key]["rule_revision"]:
            raise ValueError("runtime revision mismatch")
    if expected != seen:
        raise ValueError("incomplete runtime membership")
    return states


def decisions(entries, http, states):
    decisions = {}
    for key, entry in entries.items():
        reasons = []
        if key in http:
            reasons.append("block_plaintext")
        if states[key] == "unsupported":
            reasons.append("quarantine_constraint")
        if states[key] == "conflict":
            reasons.append("withhold_example_pending_manual_review")
        if reasons:
            decisions[key] = [entry["rule_revision"], entry["disposition"], *reasons]
    return decisions


def check_decisions(expected, reviewed):
    if expected != reviewed:
        raise ValueError("policy or rule changed, review each affected ID")


def metadata(rows, as_of, evidence_dir):
    validation = Counter(unknown=0, current=0, expired=0)
    maintenance = Counter(unknown=0, recent=0, stale=0)
    missing = 0
    for entry in rows:
        missing += entry["upstream"] is None
        status = "unknown"
        if "validation" in entry:
            status = validate_claim(entry["validation"], "validation", entry["rule_revision"],
                                    as_of, evidence_dir, subject=entry["id"])
        validation[status] += 1
        review = "unknown"
        if "maintenance" in entry:
            claim = entry["maintenance"]
            validate_claim(claim, "maintenance", entry["rule_revision"], as_of,
                           evidence_dir, subject=entry["id"])
            age = (as_of - strict_date(claim["date"])).days
            review = "stale" if age >= REVIEW_INTERVAL_DAYS else "recent"
        maintenance[review] += 1
    return {"missing_attribution": missing, "validation": validation, "maintenance": maintenance}


def inputs():
    entries = {}
    http = set()
    for filename in FILES:
        ledger = read_json(DATA / LEDGERS[filename])
        raw = read_json(DATA / filename)
        for site, row in zip(raw["sites"], ledger["rows"], strict=True):
            if site["name"] != row["name"] or row["id"] in entries:
                raise ValueError("ambiguous ledger binding")
            entries[row["id"]] = row
            if site["url"].startswith("http://"):
                http.add(row["id"])
    return entries, http


def native_review(as_of):
    # Enforce input hashes, merge fingerprints, evidence and exact candidate bytes.
    review = run(None, as_of)
    entries, http = inputs()
    states = reconcile(entries, rust_report("--review"))
    check_decisions(decisions(entries, http, states), read_json(HERE / "review21.json"))
    cohorts = {}
    for name, keys in memberships(entries).items():
        details = metadata([entries[key] for key in keys], as_of, HERE / "evidence")
        if name == "raw" and details["validation"] != review["freshness"]:
            raise ValueError("validation does not reconcile with ledger")
        if len(keys) != review[name]:
            raise ValueError("membership does not reconcile with ledger")
        cohorts[name] = {"entries": len(keys), "plaintext_blocked": len(keys & http),
                         "constraints": Counter(states[key] for key in keys), **details}
    census = {"as_of": as_of.isoformat(), "maintenance_interval_days": REVIEW_INTERVAL_DAYS,
              "dispositions": review["dispositions"], "cohorts": cohorts}
    return census, entries, http, states


def audit(as_of):
    return native_review(as_of)[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=strict_date, default=datetime.now(timezone.utc).date())
    print(json.dumps(audit(parser.parse_args().as_of), indent=2, sort_keys=True))
