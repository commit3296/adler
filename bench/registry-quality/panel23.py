"""Stage 09. Reproduce the public pre-intake cut without loading any private files."""
import argparse
from hashlib import sha256
from collections import Counter
import json
from pathlib import Path
import sys

import baseline23
import blind23
import consent23
import design23
from compare import ROOT
from merge_audit import read_json
from snapshot import digest

OUT = baseline23.OUT.parent / "stage09"
PLAN = OUT / "registration.json"
REPORT = OUT / "panel.json"
AS_OF = "2026-12-29"
SUPPRESS = 5


def account(records, reviews, *, invited, as_of, prior):
    """Steward-only raw counts. Use Vault.records(as_of) after expiry and withdrawal."""
    if type(invited) is not int or invited < 0:
        raise ValueError("invalid invitation count")
    records, reviews = list(records), list(reviews)
    counts = consent23.summary(records, as_of)
    active = consent23.active(records, as_of)
    frame = design23.population()
    decisions = blind23.assess(reviews, prior=prior)
    if active.keys() != decisions.keys():
        raise ValueError("incomplete or inactive review set")
    resolved, reasons = [], Counter(counts.pop("reasons"))
    counts.update(invited=invited, disputed=0, agreed=0, adjudicated=0)
    for row in reviews:
        key = row["id"]
        if row["split"] != "blind" or any(row[k] != v for k, v in active[key].items()):
            raise ValueError("review and permission mismatch")
        site = row["site"]
        if site not in frame or frame[site][0] != row["revision"]:
            raise ValueError("outside eligible revision")
        decision = decisions[key]
        if decision["status"] != "resolved":
            counts[decision["status"]] += 1
            reasons[decision["reason"]] += 1
            continue
        counts["agreed"] += int(decision["agreement"])
        counts["adjudicated"] += int(decision["adjudicated"])
        resolved.append(dict(id=key, site=site, group=decision["group"], reference=decision["reference"]))
    selected = design23.select(resolved)
    counts.update(resolved=len(resolved), represented=len({r["site"] for r in selected}),
                  related=len(resolved) - len(selected))
    if counts["offered"] != sum(counts[k] for k in ("withdrawn", "excluded", "disputed", "resolved")):
        raise ValueError("unreconciled panel")
    return dict(counts=counts, reasons=dict(reasons), support=design23.support(resolved))


def _small(values):
    # Suppress the entire linked table to prevent subtraction from a total.
    if isinstance(values, dict):
        return any(_small(v) for v in values.values())
    return type(values) is int and 0 < values < SUPPRESS


def aggregate(records, reviews, *, invited, as_of, prior):
    raw = account(records, reviews, invited=invited, as_of=as_of, prior=prior)
    suppressed = _small(raw)
    return dict(suppressed=suppressed, totals=None if suppressed else raw,
                status="awaiting_paired_evaluation" if raw["support"]["sufficient"] else "insufficient_evidence",
                claims_allowed=False, accuracy_dependent_changes_allowed=False, live_accuracy=None,
                metrics=dict.fromkeys(read_json(baseline23.OUT / "protocol.json")["metrics"]))


def registration(candidate_sha256):
    baseline = read_json(baseline23.RECEIPT)
    protocol = baseline23.OUT / "protocol.json"
    if digest(protocol) != baseline["protocol_sha256"] or baseline["binary_sha256"] != baseline23.BINARY:
        raise ValueError("stale stage 01 contract")
    return dict(schema_version=1, registered_on=AS_OF, baseline_sha256=digest(baseline23.RECEIPT),
                protocol_sha256=digest(protocol), design=design23.build(),
                window=dict(start=consent23.START, end=consent23.END, timezone="UTC",
                            evidence="same day as snapshot", development="before start"),
                privacy=dict(minimum_cell=SUPPRESS, suppression="withhold linked counts together",
                             retention="delete on withdrawal or before use on deadline"),
                builds=dict(target=baseline["target"], features=baseline["features"],
                            stable_sha256=baseline23.BINARY, candidate_sha256=candidate_sha256,
                            candidate_status="local working tree, final revision pending",
                            adapter_sha256=digest(ROOT / "adler-core/src/observations08.rs"),
                            decision_sha256=digest(ROOT / "adler-core/src/site.rs"),
                            lockfile_sha256=sha256(baseline23.pinned_blob("Cargo.lock")).hexdigest()),
                tools={name: digest(Path(__file__).with_name(name)) for name in
                       ("design23.py", "consent23.py", "blind23.py", "panel23.py")},
                intake_open=False, blind_set_opened=False)


def render(value):
    return json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n"


def verify(path, value):
    if path.read_bytes() != render(value).encode():
        raise ValueError(f"stale stage 09 receipt: {path.name}")


def report():
    # As of the registration cut no invitations had been sent and no offers
    # were received. Never infer a later empty panel from absent private files.
    return dict(schema_version=1, as_of=AS_OF, registration_sha256=digest(PLAN),
                eligible=read_json(PLAN)["design"]["eligible"], reason="intake_not_opened",
                **aggregate([], [], invited=0, as_of=AS_OF, prior=[]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--require-support", action="store_true",
                        help="exit 1 when the panel cannot support paired evaluation")
    parser.add_argument("--stable", type=Path)
    parser.add_argument("--candidate", type=Path)
    args = parser.parse_args()
    builds = read_json(PLAN)["builds"]
    verify(PLAN, registration(builds["candidate_sha256"]))
    for side in ("stable", "candidate"):
        artifact = getattr(args, side)
        if artifact and digest(artifact) != builds[side + "_sha256"]:
            raise ValueError("unrecognized " + side + " executable")
    result = report()
    if args.check or args.require_support:
        verify(REPORT, result)
    print(render(result), end="")
    if args.require_support and result["status"] != "awaiting_paired_evaluation":
        print("insufficient independent evidence", file=sys.stderr)
        raise SystemExit(1)
