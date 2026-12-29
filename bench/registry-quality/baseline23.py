"""Stage 01. Reproduce v0.22.0 populations and verify offline CLI selection membership."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import filters22
import lineage22
import tags22
from compare import ROOT, unique_keys
from merge_audit import fingerprint, read_json
from provenance import DATA, FILES, HERE, LEDGERS, digest
from review22 import canonical

SOURCE = "18d43f0a59caea94be44c93d199417c4f219f93a"
BINARY = "7c15d9a7acdfb1507986527678633ee276f5ac9a4d8628e8fafc267cd3eb2f45"
OUT = ROOT / "docs/evidence/v0.23.0/stage01"
RECEIPT = OUT / "baseline.json"
INITIAL = OUT.parent / "stage00"
CUSTOM = {"sites": [{"name": "LocalFixture", "url": "https://example.invalid/{username}",
                     "signals": [{"kind": "status_found", "codes": [200]}]}]}


def index(rows):
    result = {}
    for key, revision in rows:
        if not key or not revision or key in result:
            raise ValueError("ambiguous identity or missing revision")
        result[key] = revision
    return result


def cohort(revisions, keys):
    keys = sorted(keys)
    return dict(count=len(keys), ids_sha256=fingerprint(keys),
                rules_sha256=fingerprint((k, revisions[k]) for k in keys))


def compare_views(before, after):
    """Keep exited IDs in the fixed denominator. Never credit an exit as a correction."""
    shared = before.keys() & after.keys()
    return dict(fixed=cohort(before, before), full=cohort(after, after),
                joined=cohort(after, after.keys() - before.keys()),
                exited=cohort(before, before.keys() - after.keys()),
                changed=cohort(after, [k for k in shared if before[k] != after[k]]),
                unchanged=cohort(after, [k for k in shared if before[k] == after[k]]))


def cases(records):
    yield from filters22.selections(records)
    ranks = {key: site["popularity"] for file in FILES
             for key, (site, row) in tags22.paired(file).items()
             if row["disposition"] == "default" and "popularity" in site}
    for n in (5, 10, 25, 50, 100, 500):
        yield ("--top", str(n)), {k for k, rank in ranks.items() if rank <= n}


def pinned_blob(relative):
    return subprocess.check_output(["git", "--no-replace-objects", "show",
                                    f"{SOURCE}:{relative}"], cwd=ROOT)


def baseline_population():
    """Reconstruct the original denominator independently of candidate membership."""
    policy = json.loads(pinned_blob("bench/registry-quality/review21.json"),
                        object_pairs_hook=unique_keys)
    rows = []
    for ledger in LEDGERS.values():
        document = json.loads(pinned_blob("adler-core/data/" + ledger), object_pairs_hook=unique_keys)
        for row in document["rows"]:
            if row["disposition"] != "default":
                continue
            decision = policy.get(row["id"], [])
            if decision and decision[:2] != [row["rule_revision"], "default"]:
                raise ValueError("stale policy decision")
            if not tags22.BLOCKS.intersection(decision[2:]):
                rows.append((row["id"], row["rule_revision"]))
    return index(rows)


def inputs():
    files = [DATA / name for name in (*FILES, *LEDGERS.values())]
    files.extend(HERE / name for name in ("review21.json", "lineage22.json", "tags22.json"))
    result = {}
    for path in files:
        relative = path.relative_to(ROOT).as_posix()
        pinned = pinned_blob(relative)
        if path.read_bytes() != pinned:
            raise ValueError(f"input differs from v0.22.0: {relative}")
        result[relative] = digest(pinned)
    return result


def build(records):
    revisions = index((k, row["rule_revision"]) for k, (row, _) in records.items())
    groups = {name: {k for k, (r, _) in records.items() if r["disposition"] == name}
              for name in ("default", "disabled", "restricted")}
    groups["overlap"] = {k for k, (r, _) in records.items() if r["disposition"].startswith("overlap_")}
    if sum(map(len, groups.values())) != len(records):
        raise ValueError("unclassified disposition")
    policy = read_json(HERE / "review21.json")
    groups["combined"] = groups.pop("default")
    groups["base"] = {k for k in groups["combined"] if k.startswith("base-")}
    groups["blocked"] = {k for k in groups["combined"]
                         if tags22.BLOCKS.intersection(policy.get(k, [])[2:])}
    groups["ceiling"] = groups["combined"] - groups["blocked"]
    origins = {k for k, v in lineage22.verified_rows().items() if v["disposition"] != "confirmed"}
    gaps = set(tags22.verified_rows())
    queue = {"origin": origins, "tag": gaps, "both": origins & gaps, "open": origins | gaps}
    scopes = {name: cohort(revisions, keys) for name, keys in groups.items()}
    scopes["custom"] = dict(count=1, lineage="unknown", fixture_sha256=digest(canonical(CUSTOM)))
    selected = [{"flags": flags, **cohort(revisions, keys)} for flags, keys in cases(records)]
    if len(selected) != 295 or len({c["flags"] for c in selected}) != 295:
        raise ValueError("missing or duplicate selection")
    current = {k: revisions[k] for k in groups["ceiling"]}
    return dict(schema_version=1, source=SOURCE, target="aarch64-apple-darwin",
                features=["impersonate"], binary_sha256=BINARY, inputs=inputs(),
                protocol_sha256=digest((OUT / "protocol.json").read_bytes()),
                stage00_sha256=digest((INITIAL / "baseline.json").read_bytes()),
                scopes=scopes, selections=selected, comparison=compare_views(baseline_population(), current),
                review={label: {name: cohort(revisions, keys & population)
                                for name, keys in queue.items()}
                        for label, population in (("raw", set(records)), ("ceiling", current.keys()))},
                independent=dict(status="unavailable", observations=0, claims_allowed=False,
                                 metrics={k: None for k in read_json(OUT / "protocol.json")["metrics"]}))


def verify_binary(binary, records, stable):
    if stable and digest(binary.read_bytes()) != BINARY:
        raise ValueError("wrong release binary")
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(PATH=os.defpath, HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp)
        def run(*args):
            return subprocess.run([binary, *args], cwd=tmp, env=env, capture_output=True,
                                  stdin=subprocess.DEVNULL, text=True, timeout=30, check=True)
        if stable and run("--version").stdout.split() != [
                "adler", "0.22.0", "commit:", SOURCE[:12], "target:", "aarch64-apple-darwin",
                "features:", "impersonate"]:
            raise ValueError("wrong release identity")
        custom = Path(tmp) / "local.json"
        custom.write_bytes(canonical(CUSTOM))
        scope = json.loads(run("--sites", custom, "--coverage", "--format", "json").stdout)
        if any(scope[k] != v for k, v in dict(catalog="custom", lineage="unknown", listed=1,
                                               unknown_validation=1, unknown_upstream=1).items()):
            raise ValueError("custom lineage changed")
        def check_listing(case):
            flags, keys = case
            names = [records[k][0]["name"] for k in keys]
            if len(set(names)) != len(names):
                raise ValueError("ambiguous listing join")
            result = subprocess.run([binary, "--list-sites", *flags], cwd=tmp, env=env,
                                    capture_output=True, text=True, timeout=30)
            filters22.verify_listing(result, names)
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(check_listing, cases(records)))
        command = [sys.executable, "-B", INITIAL / "check.py", binary]
        if not stable:
            command.append(DATA / "sherlock.reviewed.json")
        counts = subprocess.check_output(command, cwd=ROOT)
        if counts != (INITIAL / "baseline.json").read_bytes():
            raise ValueError("stage 00 coverage changed")


def verify(actual, expected):
    if canonical(actual) != canonical(expected):
        raise ValueError("stale stage 01 baseline or membership change")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--stable", type=Path)
    group.add_argument("--candidate", type=Path)
    args = parser.parse_args()
    records = filters22.inventory()
    report = build(records)
    if args.check:
        verify(report, read_json(RECEIPT))
    if args.stable or args.candidate:
        verify_binary((args.stable or args.candidate).resolve(strict=True), records, bool(args.stable))
    if args.check:
        print("Stage 01 verified. Independent accuracy unavailable.")
    else:
        print(json.dumps(report, indent=2, sort_keys=True))
