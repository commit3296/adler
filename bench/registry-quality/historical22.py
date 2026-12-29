"""Stage 10 offline votes and invariant regressions, replayed in each source tree."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib

import invariants
from compare import ROOT, unique_keys, validate_cases
from snapshot import RELEASES, SUITE, digest, parse_report

QUALITY = Path("bench/registry-quality")
PROBE = Path("scripts/audit_saved_reports.py")
VOTES = ROOT / QUALITY / "history/v0.20.0.json"
# These inputs and harnesses must match the v0.21.0 release in both trees.
LOCKS = {
    QUALITY / "invariants-v2.json": "31d7b52016357ce6b7ba69d5065ee9c466844edb16c899a9b425808e7fc101ef",
    QUALITY / "invariants.py": "1abb7dd279137e8706d22f9ec9a8c3631a6527b60e5e682c37c820c0115d83cb",
    QUALITY / "metadata.py": "1517ad4df7bf2d98cf1af6885ef108007e67309a78ee0b3a2d2a976587735a9d",
    PROBE: "31305cb799bb6f04fced0607fccb2da685ea9d95fe38b8cca0fb78cb705543b5",
}
# Twelve labelled IDs represent ten different ordered arrays and four flag states.
# Contradictory labels on an identical input do not create independent parents.
SAME_INPUT = {"absent-04": "present-01", "absent-06": "present-06"}
ABSTAIN = {"present-05", "absent-05", "present-06", "absent-06"}


def vote_contract():
    # Only the unchanged input and historical expectations come from v0.20.0.
    # Both observed sides below are freshly executed.
    if digest(VOTES) != RELEASES["v0.20.0"][1]:
        raise ValueError("historical vote contract changed")
    data = json.loads(VOTES.read_bytes(), object_pairs_hook=unique_keys)
    validate_cases(data["cases"], data["synthetic"])
    return data


def observation(outcome=None):
    return {"state": "returned", "outcome": outcome}


def vote_rows(contract, baseline, candidate):
    sides = []
    for counts, cases in (baseline, candidate):
        validate_cases(cases, counts)
        sides.append({case["id"]: case["observed"] for case in cases})
    rows = []
    for case in contract["cases"]:
        key = case["id"]
        if sides[0][key] != case["observed"]:
            raise ValueError("unexpected historical vote baseline")
        rows.append(dict(id=key, parent=SAME_INPUT.get(key, key), split="historical",
                         family="votes", reference=key.split("-")[0],
                         expected="uncertain" if key in ABSTAIN else case["expected"],
                         baseline=observation(sides[0][key]), candidate=observation(sides[1][key])))
    return rows


def check_invariants(receipt, version):
    manifest = invariants.read_manifest()
    expected = dict(suite=manifest["suite"], total=18, distinct_scenarios=18,
                    generated_variants=0, failed=0, unresolved=0, version=f"adler {version}",
                    manifest_sha256=LOCKS[QUALITY / "invariants-v2.json"], saved_probe_sha256=LOCKS[PROBE])
    cases = {item["id"]: dict(id=item["id"], passed=True, consumers=dict.fromkeys(item["consumers"], True))
             for item in manifest["cases"]}
    # Strict JSON types prevent true == 1 and false == 0 from masking altered receipts.
    meta = {k: v for k, v in receipt.items() if k != "cases"}
    if json.dumps(meta, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError("invariant totals, version or input digests changed")
    seen = set()
    for item in receipt["cases"]:
        key = item["id"]
        if key in seen or json.dumps(item, sort_keys=True) != json.dumps(cases.get(key), sort_keys=True):
            raise ValueError("duplicate, missing or failing invariant consumer")
        seen.add(key)
    if len(seen) != 18 or seen != cases.keys():
        raise ValueError("incomplete invariant receipt")


def invariant_rows(baseline, candidate, candidate_version):
    check_invariants(baseline, "0.21.0")
    check_invariants(candidate, candidate_version)
    rows = []
    for case in invariants.read_manifest()["cases"]:
        family = "saved" if "checks" in case else "rust" if "rust" in case else "metadata"
        rows.append(dict(id=case["id"], parent=case["id"], split="historical", family=family,
                         reference=None, expected=None, baseline=observation(), candidate=observation()))
    return rows


def replay(source, binary, suite_digest):
    for path, expected in {SUITE: suite_digest, **LOCKS}.items():
        if digest(source / path) != expected:
            raise ValueError(f"historical input changed: {path}")
    env = dict(os.environ, CARGO_TARGET_DIR=str(ROOT / "target"))
    votes = subprocess.check_output(
        ["cargo", "test", "--offline", "--locked", "-p", "adler-core", "--lib",
         "synthetic_quality::synthetic_vote_report", "--", "--exact", "--nocapture", "--format=terse"],
        cwd=source, env=env, text=True, timeout=600)
    receipt = subprocess.check_output(
        [sys.executable, QUALITY / "invariants.py", binary.resolve()],
        cwd=source, env=env, timeout=600)
    return parse_report(votes), json.loads(receipt, object_pairs_hook=unique_keys)


def collect(baseline_root, binary):
    """Compare the extracted release and the checkout using isolated synthetic histories."""
    contract = vote_contract()
    previous, old_inv = replay(Path(baseline_root), Path(binary), contract["suite_sha256"])
    current, new_inv = replay(ROOT, ROOT / "target/debug/adler", contract["suite_sha256"])
    version = tomllib.loads((ROOT / "Cargo.toml").read_text())["workspace"]["package"]["version"]
    return dict(votes=vote_rows(contract, previous, current),
                invariants=invariant_rows(old_inv, new_inv, version))
