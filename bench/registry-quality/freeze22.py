"""Freeze stage 09 synthetic inputs. No scoring or model invocation."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import cohort06
import parents22
import reviewer22
import variants22
from compare import ROOT

HERE = Path(__file__).resolve().parent
EVIDENCE = ROOT / "docs/evidence/v0.22.0/stage09"
SUITE = "fictional-directories-v1"
INPUTS = ("parents22.py", "parents22.json", "variants22.py", "reviewer22.py", "freeze22.py",
          "cohort06.py", "cohort06.json")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def fingerprint(value):
    return sha256(canonical(value)).hexdigest()


def dimensions(rows):
    """Literal signals and parameter-free signal shapes are separate from identities."""
    return {
        "parents": {r["parent"] for r in rows},
        "usernames": {r["fixture"]["username"].casefold() for r in rows},
        "payloads": {fingerprint(r["fixture"]) for r in rows},
        "signals": {fingerprint(r["fixture"]["signals"]) for r in rows},
        "shapes": {tuple(sorted(s["kind"] for s in r["fixture"]["signals"])) for r in rows},
    }


def shared(left, right):
    overlap = {name: len(values & right[name]) for name, values in left.items()}
    for name in ("parents", "templates", "usernames", "payloads"):
        if overlap[name]:
            raise ValueError(f"shared {name} between independent sets")
    return overlap


def support(rows):
    result = {}
    for family in cohort06.FAMILIES:
        subset = [r for r in rows if r["family"] == family]
        counts = Counter(r["reference"] for r in subset)
        parents = {r["parent"] for r in subset}
        expected = Counter(r["expected"] for r in subset)
        if (len(parents) != 4 or counts != dict.fromkeys(cohort06.REFERENCES, 4)
                or expected != {"found": 3, "not_found": 3, "uncertain": 6}):
            raise ValueError("insufficient family support or changed policy")
        result[family] = dict(parents=len(parents), primary=len(subset),
                              references=dict(counts), required=dict(expected))
    return result


def grouping(data, rows, variants):
    primary = {row["id"]: row for row in rows}
    if len(primary) != 120 or len(primary) != len(rows):
        raise ValueError("invalid primary roster")
    seen = set(primary)
    for batch in variants.values():
        for child in batch:
            source = primary.get(child["primary_id"])
            if child["id"] in seen or source is None or any(
                    child[k] != source[k] for k in ("parent", "family", "split", "reference")):
                raise ValueError("duplicate or detached compatibility case")
            seen.add(child["id"])
    groups, splits = {}, {}
    for name in cohort06.SPLITS:
        sample = [row for row in rows if row["split"] == name]
        parents = [p for p in data["parents"] if p["split"] == name]
        dims = dimensions(sample)
        dims["templates"] = {p["template"] for p in parents}
        if (len(sample) != 60 or len(dims["parents"]) != 20 or len(dims["templates"]) != 20
                or dims["parents"] != {p["id"] for p in parents} or len(dims["usernames"]) != 60):
            raise ValueError("incomplete or aliased split")
        groups[name] = dims
        splits[name] = dict(families=support(sample), unique={k: len(v) for k, v in dims.items()},
                            compatibility={k: sum(r["split"] == name for r in batch)
                                           for k, batch in variants.items()})
    old = cohort06.read_manifest()
    previous = dimensions([dict(parent=r["source_group"], fixture={k: r[k] for k in
                           ("username", "body", "status", "final_url", "signals")})
                           for r in cohort06.controls()])
    previous["templates"] = {s["template"] for s in old["sources"]}
    combined = {k: groups["development"][k] | groups["sealed"][k] for k in previous}
    return dict(splits=splits, shared=shared(groups["development"], groups["sealed"]),
                shared_with_stage06=shared(combined, previous))


def build():
    data = parents22.load()
    if canonical(data) != canonical(parents22.generate()):
        raise ValueError("directory file differs from generator")
    primary = parents22.primary(data)
    variants = variants22.build(primary)
    review = reviewer22.check(data, primary, variants)
    groups = grouping(data, primary, variants)
    batches = {"primary": primary, **variants}
    # Bind the whole rows, including order, parentage, references, policy and reasons.
    freeze = dict(schema_version=1, suite=SUITE, prepared_by="Codex root",
                  inputs={name: sha256((HERE/name).read_bytes()).hexdigest() for name in INPUTS},
                  batches={k: dict(rows=len(v), sha256=fingerprint(v)) for k, v in batches.items()},
                  grouping=groups, independent_checks=review)
    return freeze, batches


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--draft", action="store_true", required=True,
                        help="print the proposed receipt for review, without approval or scoring")
    parser.parse_args()
    print(json.dumps(build()[0], sort_keys=True, indent=2, allow_nan=False))
