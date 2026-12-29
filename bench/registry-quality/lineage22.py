"""Review the v0.21.0 attribution gaps from local Git objects. Publish only aggregates."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess

from compare import ROOT, unique_keys
from merge_audit import read_json
from provenance import digest, revision

BASE = "9c74fe829fe28e458b1ece1ad9bcd42f5d514952"
PATH = "adler-core/data/sites.json"
RECEIPT = Path(__file__).with_suffix(".json")
INITIAL = "1b0e7fdcc0b8e01cd5aec62c93bd3a914322a306"
BEFORE_MERGE = "d21aa4b8962155d89a06c003156e396a649f5ec9"
LICENSE_NOTE = "NOTICE.md#base-registry (MIT, retain both notices)"
REVIEWER = "Codex offline lineage review, 2026-12-29"

# Only these commits explicitly identify the imported subjects in their
# messages. Check the actual added row and retain the literal citation.
IMPORTS = {
    "7fb76acd48744e2812539aa61b8ed7cb0a01a2f6": 1,
    "c60d2b2bc5df638c4a55c201bf23c5ebec409082": 13,
    "9a1b9d021de0adb09f0fc7c31339ceb37bd71963": 6,
}
ALIASES = {"WordPressOrg": "WordPress (and .org)", "PSNProfiles.com": "PSNProfiles"}

# One review per changed template. Preserve intermediate changes as well.
# The initial bundle's generic attribution cannot identify the replacement.
CHANGES = {
    ("36949b9",): "The combined service update introduced a local replacement.",
    ("b8f9cb0",): "The session-specific rewrite superseded the original template.",
    ("ba9173d",): "The multi-entry repair replaced this destination.",
    ("02b5832",): "The restoration used a different service interface.",
    ("9539a56", "1a3b8db"): "Two replacements straddle the supplementary import.",
    ("64e8521",): "The maintainer-specific rewrite changed the template.",
}


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=ROOT, timeout=30)


def document(commit, path):
    return json.loads(git("show", f"{commit}:{path}"), object_pairs_hook=unique_keys)


def history():
    """Yield first-parent base changes through the pinned release, oldest first."""
    commits = git("rev-list", "--reverse", "--first-parent", BASE, "--", PATH).decode().splitlines()
    if len(commits) != 45 or commits[0] != INITIAL:
        raise ValueError("incomplete pinned registry history, use a full checkout")
    for commit in commits:
        yield commit, document(commit, PATH)


def track(names, snapshots):
    """Reject broken continuity, even when the final names and counts agree."""
    traces = {}
    for commit, snapshot in snapshots:
        seen = set()
        for row in snapshot["sites"]:
            name = row["name"]
            if name not in names:
                continue
            if name in seen:
                raise ValueError("duplicate historical name")
            seen.add(name)
            trace = traces.setdefault(name, {"first_commit": commit, "templates": [], "rules": []})
            for field, value in (("templates", digest(row["url"].encode())),
                                 ("rules", revision(row, snapshot.get("engines", {})))):
                if not trace[field] or trace[field][-1][1] != value:
                    trace[field].append((commit, value))
        if traces.keys() != seen:
            raise ValueError("discontinuous first-parent name history")
    if traces.keys() != names:
        raise ValueError("unmatched historical rows")
    return traces


def classify(name, trace, anchor, messages):
    first = trace["first_commit"]
    template_changes = [commit for commit, _ in trace["templates"][1:]]
    changed = anchor != trace["templates"][-1][1]
    upstream = None
    evidence = {}
    if first in IMPORTS:
        citation = ALIASES.get(name, name)
        message = messages.get(first, "")
        if not re.search(r"\bSherlock\b", message) or not re.search(
                rf"(?<!\w){re.escape(citation)}(?!\w)", message):
            raise ValueError("missing subject in reviewed import message")
        evidence["citation_sha256"] = digest(citation.encode())
    if changed:
        key = tuple(commit[:7] for commit in template_changes)
        if key not in CHANGES or first != INITIAL:
            raise ValueError("unexpected template transition")
        reason = CHANGES[key]
    elif template_changes:
        raise ValueError("unexpected template reversal")
    elif first == INITIAL:
        reason = "Only a registry-wide import notice survives for this entry."
    elif first not in IMPORTS:
        raise ValueError("unreviewed import batch")
    elif len(trace["rules"]) != 1:
        reason = "Named import followed by a change to the effective rule."
    else:
        upstream = "sherlock"
        reason = "Named import with the same effective rule through the release."
    return dict(batch="changed" if changed else first[:7], first_commit=first,
                changed_template=changed, template_changes=template_changes,
                templates=trace["templates"], rules=trace["rules"],
                rule_revision=trace["rules"][-1][1], reviewer=REVIEWER, license_note=LICENSE_NOTE,
                disposition="confirmed" if upstream else "unresolved", upstream=upstream, reason=reason,
                **evidence)


def review():
    ledger = document(BASE, "adler-core/data/sites.provenance.json")["rows"]
    gaps = [row for row in ledger if row["upstream"] is None]
    names = {row["name"] for row in gaps}
    if len(names) != 360 or len(gaps) != 360 or len({row["id"] for row in gaps}) != 360:
        raise ValueError("ambiguous or missing attribution cohort")
    anchor = {r["name"]: digest(r["url"].encode()) for r in document(BEFORE_MERGE, PATH)["sites"]}
    traces = track(names, history())
    if Counter(t["first_commit"] for t in traces.values()) != {INITIAL: 340, **IMPORTS}:
        raise ValueError("first appearance mismatch")
    messages = {commit: git("show", "-s", "--format=%B", commit).decode() for commit in IMPORTS}
    rows = {}
    for entry in gaps:
        name = entry["name"]
        row = classify(name, traces[name], anchor[name], messages)
        if row["rule_revision"] != entry["rule_revision"]:
            raise ValueError("terminal rule differs from the pinned ledger")
        rows[entry["id"]] = row
    changed = [tuple(c[:7] for c in r["template_changes"]) for r in rows.values() if r["changed_template"]]
    if len(changed) != len(CHANGES) or set(changed) != CHANGES.keys():
        raise ValueError("incomplete changed template review")
    return rows


def receipt(rows):
    batches = {}
    for batch in ("changed", INITIAL[:7], *(key[:7] for key in IMPORTS)):
        subset = {key: row for key, row in rows.items() if row["batch"] == batch}
        counts = Counter(row["disposition"] for row in subset.values())
        if set(counts) - {"confirmed", "unresolved", "contested"}:
            raise ValueError("unreviewed disposition")
        canonical = json.dumps(subset, sort_keys=True, separators=(",", ":"), allow_nan=False)
        batches[batch] = dict(entries=len(subset), confirmed=counts["confirmed"],
                              contested=counts["contested"], unresolved=counts["unresolved"],
                              sha256=digest(canonical.encode()))
    if sum(batch["entries"] for batch in batches.values()) != len(rows):
        raise ValueError("unknown attribution batch")
    return dict(schema_version=1, commit=BASE, anchor=BEFORE_MERGE, reviewer=REVIEWER,
                license_note=LICENSE_NOTE, batches=batches)


def verified_rows():
    """Bind the local per-ID decision table to the reviewed aggregate digests."""
    rows = review()
    if json.dumps(receipt(rows), sort_keys=True) != json.dumps(read_json(RECEIPT), sort_keys=True):
        raise ValueError("attribution review differs from frozen receipt")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    print(json.dumps(receipt(verified_rows() if parser.parse_args().check else review()), indent=2))
