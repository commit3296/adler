"""Compare the dated native census and cohort fingerprints, or emit an operational report."""
import argparse
from collections import Counter
import json

from catalog09 import CENSUS
from merge_audit import fingerprint, read_json
from provenance import HERE, digest, strict_date
from review21 import memberships, native_review

RECEIPT = HERE / "review22.json"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def receipt(census, entries, http, states):
    """Bind every native state to its ID and ledger entry without emitting private rows."""
    cohorts = memberships(entries)
    if set(census["cohorts"]) != set(cohorts) or set(states) != set(entries):
        raise ValueError("unreconciled cohort or constraint membership")
    if not http <= set(entries) or set(states.values()) - {"compiled", "none", "unsupported", "conflict"}:
        raise ValueError("invalid policy classification")
    rosters = {}
    for name, keys in cohorts.items():
        row = census["cohorts"][name]
        if (row["entries"] != len(keys) or row["plaintext_blocked"] != len(keys & http)
                or row["constraints"] != dict(Counter(states[k] for k in keys))
                or any(sum(row[field].values()) != len(keys) for field in ("validation", "maintenance"))):
            raise ValueError(f"{name} census does not reconcile")
        rosters[name] = fingerprint((key, digest(canonical(entries[key])), key in http, states[key])
                                    for key in keys)
    return {"schema_version": 1, "as_of": census["as_of"],
            "census_sha256": digest(canonical(census)), "roster_sha256": rosters}


def verify(census, actual, archived, expected):
    if census["as_of"] != archived["as_of"] or census["as_of"] != expected["as_of"]:
        raise ValueError("cannot compare different review dates")
    if canonical(census) != canonical(archived):
        raise ValueError("native census differs from reviewed archive")
    if canonical(actual) != canonical(expected):
        raise ValueError("native roster or receipt changed")


def report(as_of, check=False):
    census, entries, http, states = native_review(as_of)
    actual = receipt(census, entries, http, states)
    if check:
        verify(census, actual, read_json(CENSUS), read_json(RECEIPT))
    return {"census": census, "receipt": actual}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=strict_date, required=True)
    parser.add_argument("--check", action="store_true", help="require a match with the frozen review")
    args = parser.parse_args()
    print(json.dumps(report(args.as_of, args.check), indent=2, sort_keys=True))
