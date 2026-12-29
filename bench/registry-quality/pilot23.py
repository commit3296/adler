"""Verify the v0.23 attribution pilot and reconcile all open metadata IDs offline."""
import argparse
from collections import Counter
import json
from pathlib import Path

import baseline23
import filters22
import lineage22
import metadata23
import origins23
import tags22
import topics23
from merge_audit import fingerprint, read_json
from provenance import DATA, digest, revision
from review22 import canonical

OUT = metadata23.EVIDENCE / "stage06"
OVERLAY = DATA / "sherlock.reviewed.json"
SECOND = OUT / "independent.json"
RECEIPT = OUT / "pilot.json"
PILOT_SIZE = 25
REVIEW_DIGEST = "5462e230c42baf588399366fbed3b63e97beb7e44247ef3d2acf8955eb652fc8"


def batches(population, origins, tags):
    return {"dual": sorted(population & origins & tags),
            "origin_only": sorted((population & origins) - tags),
            "tag_only": sorted((population & tags) - origins)}


def delta(before, after, *, approved, previously_closed):
    """Maps contain every fixed ID, including clean rows. Lost IDs cannot earn credit."""
    if before.keys() != after.keys():
        raise ValueError("fixed population changed")
    closed, opened, reopened, partial = set(), set(), set(), set()
    for key, old in before.items():
        new = after[key]
        if old - new != approved.get(key, set()):
            raise ValueError("unsupported correction or stale decision")
        if old and not new:
            closed.add(key)
        if not old and new:
            (reopened if key in previously_closed else opened).add(key)
        if old and new and old - new:
            partial.add(key)
    if approved.keys() - before.keys():
        raise ValueError("correction outside cohort")
    old_count = sum(map(bool, before.values()))
    current = sum(map(bool, after.values()))
    return dict(before=old_count, after=current, closed=len(closed), partial=len(partial),
                new=len(opened), reopened=len(reopened), net_closures=old_count-current,
                improved=current < old_count)


def states(population, origins, tags):
    return {k: {field for field, ids in (("origin", origins), ("tag", tags)) if k in ids}
            for k in population}


def verify_archive(review, folder=None):
    """Check archived Git inputs in CI. Recheck the private reproduction files when available."""
    if (review["initial_commit"] != lineage22.INITIAL
            or review["secondary_commit"] != origins23.FIELD_COMMIT
            or review["source"] != baseline23.SOURCE):
        raise ValueError("unrecognized archive chain")
    hashes = review["digests"]
    for commit, script, data in [(lineage22.INITIAL, "import.py", "initial.json"),
                                 (origins23.FIELD_COMMIT, "second.py", "d036.json")]:
        for file, label in [("scripts/import_sherlock.py", script), (lineage22.PATH, data)]:
            if digest(lineage22.git("show", f"{commit}:{file}")) != hashes[label]:
                raise ValueError("archival Git input changed")
    if hashes["initial.json"] != hashes["reproduced.json"]:
        raise ValueError("initial reproduction mismatch")
    if folder is not None:
        for name in ("upstream.json", "reproduced.json", "reproduced2.json"):
            if digest((folder / name).read_bytes()) != hashes[name]:
                raise ValueError("archive evidence mismatch")
        expected = origins23.snapshot(origins23.FIELD_COMMIT)
        rows = read_json(folder / "reproduced2.json")["sites"]
        if (len(rows) != 411 or {r["name"] for r in rows} != expected.keys()
                or any(revision(row, {}) != revision(expected[row["name"]], {}) for row in rows)):
            raise ValueError("second reproduction differs in effective rules")


def reconcile(keys, revisions, origins, topics, second, overlay):
    if (len(keys) != PILOT_SIZE or list(keys) != sorted(set(keys))
            or any(set(keys) != rows.keys() for rows in (origins, topics, second, overlay))):
        raise ValueError("missing, duplicated or extra pilot ID")
    decisions = {}
    for key in keys:
        source, topic, other = origins[key], topics[key], second[key]
        rev = revisions[key]
        if overlay[key] != rev or any(r["rule_revision"] != rev for r in (source, topic, other)):
            raise ValueError("stale pilot revision")
        initial = source["reason"] == "bundle_only"
        chain = "initial" if initial else "secondary"
        if (source["decision"] != "defer" or source["reason"] not in {"bundle_only", "field_only"}
                or initial != (source["evidence"]["initial_revision"] == rev)
                or other["origin"] != "confirm" or other["topic"] != topic["decision"]
                or topic["decision"] != "defer" or not other["reason"].startswith(chain + "_")
                or other["supplementary"] != topic["evidence"]["supplementary_match"]
                or (not initial and other["secondary_example_override"])):
            raise ValueError("review disagreement")
        decisions[key] = dict(rule_revision=rev, upstream="sherlock", evidence=chain,
                              local_trace_sha256=metadata23.sha(source), topic=topic["decision"],
                              topic_reason=topic["reason"], proposed_topics=topic["proposed_topics"],
                              topic_trace_sha256=metadata23.sha(topic))
    return decisions


def report(archive=None):
    if digest(SECOND.read_bytes()) != REVIEW_DIGEST:
        raise ValueError("independent review changed")
    second = read_json(SECOND)
    verify_archive(second, archive)
    records = filters22.inventory()
    baseline = read_json(baseline23.RECEIPT)
    baseline23.verify(baseline23.build(records), baseline)
    revisions = {k: r["rule_revision"] for k, (r, _) in records.items()}
    ceiling = set(baseline23.baseline_population())
    elsewhere = revisions.keys() - ceiling
    origin = {k for k, trace in lineage22.verified_rows().items() if trace["disposition"] != "confirmed"}
    tags = set(tags22.verified_rows())
    inside = batches(ceiling, origin, tags)
    outside = batches(elsewhere, origin, tags)
    keys = inside["dual"][:PILOT_SIZE]
    if fingerprint(keys) != topics23.PILOT:
        raise ValueError("pilot order changed")
    overlay = read_json(OVERLAY)
    decisions = reconcile(keys, revisions, origins23.review(keys), topics23.review(keys),
                          second["rows"], overlay)
    after = origin - overlay.keys()
    scopes = {}
    for scope, ids in (("ceiling", ceiling), ("outside", elsewhere)):
        corrections = {k: {"origin"} for k in ids & overlay.keys()}
        change = delta(states(ids, origin, tags), states(ids, after, tags),
                       approved=corrections, previously_closed=set())
        scopes[scope] = dict(delta=change, remaining=batches(ids, after, tags))
    default = {k for k, (r, _) in records.items() if r["disposition"] == "default"}
    shipping_blanks = {k for k, (r, _) in records.items() if r["upstream"] is None}
    if not overlay.keys() <= shipping_blanks & ceiling:
        raise ValueError("cannot overwrite an existing or excluded attribution")
    return dict(schema_version=1, source=baseline23.SOURCE, reviewed="2026-12-29",
                stage01_sha256=digest(baseline23.RECEIPT.read_bytes()),
                independent_sha256=REVIEW_DIGEST, overlay_sha256=digest(OVERLAY.read_bytes()),
                before=dict(ceiling=inside, outside=outside), after=scopes, pilot=decisions,
                reviewed_origin_gaps=len(after), open_ids=len(after | tags),
                shipped_unknown={name: dict(before=len(ids & shipping_blanks),
                                            after=len((ids & shipping_blanks) - overlay.keys()))
                                 for name, ids in (("raw", set(records)), ("default", default),
                                                   ("ceiling", ceiling))},
                evidence=Counter(d["evidence"] for d in decisions.values()),
                topics=Counter(d["topic_reason"] for d in decisions.values()),
                restrictions_changed=0, rule_revisions_changed=0, filter_memberships_changed=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="also check the three local reproduction files")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = report(args.archive)
    if args.check:
        if canonical(result) != canonical(read_json(RECEIPT)):
            raise ValueError("stage 06 pilot or review queue changed")
        print(json.dumps(result["after"]["ceiling"]["delta"], sort_keys=True))
    else:
        print(json.dumps(result, sort_keys=True, indent=2))
