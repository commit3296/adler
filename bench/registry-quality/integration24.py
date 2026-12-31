"""Freeze v0.23 offline integration examples and both catalog inventories."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

import baseline23
import filters22
import lineage22
import tags22
from compare import ROOT, unique_keys
from merge_audit import read_json
from provenance import DATA, FILES, HERE, LEDGERS
from review22 import canonical

SOURCE = "2bdbde996d2985d7cca644c2527fc4426c536b82"
BINARY = "b1e16d2b449f22561d4f55daf1908ec37709f2be7bb5ca55084276ada541671e"
QUALITY = "e06aa38a594cf18926fb7a2a4368b5385c6aaac68677fdbeddb84a36cbe3d996"
OUT = ROOT / "docs/evidence/v0.24.0/stage01"
EXAMPLES = ROOT / "examples/integration"
QUERIES = ({}, {"top": 50}, {"only": ["missingmarker07"]}, {"top": 0},
           {"tag": ["maps"]}, {"top": 5})
INVALID = ({"toop": 50}, {"filter": {"top": 50}}, {"top": "bad"})


def sha(data):
    return hashlib.sha256(data).hexdigest()


def inventory():
    records = filters22.inventory()
    files = [DATA / name for name in (*FILES, *LEDGERS.values(), "sherlock.reviewed.json")]
    files += [HERE / name for name in ("review21.json", "lineage22.json", "taxonomy23.json")]
    pins = {}
    for path in files:
        key = path.relative_to(ROOT).as_posix()
        raw = subprocess.check_output(["git", "--no-replace-objects", "show", f"{SOURCE}:{key}"], cwd=ROOT)
        if raw != path.read_bytes():
            raise ValueError(f"unreviewed catalog change in {key}")
        pins[key] = sha(raw)
    revisions = {k: r["rule_revision"] for k, (r, _) in records.items()}
    overlay = read_json(DATA / "sherlock.reviewed.json")
    if len(overlay) != 25 or any(revisions.get(k) != rev for k, rev in overlay.items()):
        raise ValueError("stale reviewed attribution")
    pending = {k for k, r in lineage22.verified_rows().items() if r["disposition"] == "confirmed"}
    origin = {k for k, (r, _) in records.items() if r["upstream"] is None} - overlay.keys()
    tags = {k for f in FILES for k, (site, _) in tags22.paired(f).items() if not tags22.descriptive(site)}
    topics = set(read_json(HERE / "taxonomy23.json")["roles"]["topic"])
    topic_gap = {k for k, (_, labels) in records.items() if topics.isdisjoint(labels)}
    policy = read_json(HERE / "review21.json")
    blocked = {k for k, row in policy.items() if tags22.BLOCKS.intersection(row[2:])}
    selections = list(baseline23.cases(records))
    groups = dict(selections)
    if len(groups) != 295 or len(selections) != len(groups) or not pending <= origin:
        raise ValueError("incomplete catalog baseline")
    default = groups[()]
    scopes = dict(raw=set(records), default=default, ceiling=default-blocked, base=groups["--no-wmn",])
    reviewed = origin - pending
    masks = dict(origin=origin, pending=pending, tag=tags, topic=topic_gap,
                 shipped=origin | tags, review=reviewed | tags, both=reviewed & tags,
                 origin_only=reviewed-tags, tag_only=tags-reviewed)
    cohorts = {scope: {name: baseline23.cohort(revisions, ids & mask)
                       for name, mask in dict(masks, total=ids).items()}
               for scope, ids in scopes.items()}
    cuts = [[flags, baseline23.cohort(revisions, ids)] for flags, ids in sorted(selections)]
    return dict(source=SOURCE, inputs=pins, cohorts=cohorts, selections=len(cuts),
                selections_sha256=sha(canonical(cuts)), overlay=len(overlay),
                release_cli_macos_arm64_sha256=BINARY, quality_schema3_sha256=QUALITY)


def examples(binary):
    with tempfile.TemporaryDirectory() as tmp:
        history = Path(tmp) / "history"
        history.mkdir()

        def run(*args):
            data = subprocess.check_output([binary, "--scans-dir", history, *args], cwd=tmp,
                    env=dict(PATH=os.defpath, HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp),
                    timeout=30, stdin=subprocess.DEVNULL)
            return json.loads(data, object_pairs_hook=unique_keys)

        cases = []
        for q in QUERIES:
            args = [part for key, value in q.items()
                    for item in (value if isinstance(value, list) else [value])
                    for part in ("--" + key.replace("_", "-"), str(item))]
            value = run("--coverage", "--format", "json", "--no-wmn", *args)
            cases.append(dict(request=q, response=value))
        combined = run("--coverage", "--format", "json")
        if list(history.iterdir()):
            raise ValueError("preview wrote history")
        source = EXAMPLES / "incomplete-scan.json"
        path = history / source.name
        path.write_bytes(source.read_bytes())
        report = run("--report-scan", source.stem, "--report-format", "json")
        if list(history.iterdir()) != [path] or path.read_bytes() != source.read_bytes():
            raise ValueError("history changed")
        expected = read_json(EXAMPLES / "incomplete.json")
        verify(expected, report)
        return dict(base=cases, combined=combined, invalid=list(INVALID),
                    native_sha256=sha(path.read_bytes()), report_sha256=sha(canonical(expected)))


def verify(reference, value):
    """Frozen fields are required. Extra response fields are forward compatible."""
    if type(value) is not type(reference):
        raise ValueError("type drift")
    if isinstance(reference, dict):
        for key, item in reference.items():
            if key not in value:
                raise ValueError(f"missing field {key}")
            verify(item, value[key])
    elif isinstance(reference, list):
        for pair in zip(reference, value, strict=True):
            verify(*pair)
    elif value != reference:
        raise ValueError("value drift")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--release-quality", type=Path, help="require pinned macOS release CLI and schema 3")
    args = parser.parse_args()
    binary = args.binary.resolve()
    if args.release_quality:
        if sha(binary.read_bytes()) != BINARY or sha(args.release_quality.read_bytes()) != QUALITY:
            raise ValueError("unrecognized v0.23 release artifacts")
        baseline23.verify_binary(binary, filters22.inventory(), stable=False)
    actual = dict(inventory=inventory(), examples=examples(binary))
    baseline = read_json(OUT / "reference.json")
    if canonical(actual["inventory"]) != canonical(baseline["inventory"]):
        raise ValueError("catalog inventory changed")
    verify(baseline["examples"], actual["examples"])
    print(sha(canonical(actual)))
