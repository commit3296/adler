"""Stage 06 pilot. Distinguish field history from a whole-rule import citation."""
from collections import Counter
import re

import lineage22
import tags22
from baseline23 import SOURCE
from lineage22 import INITIAL, PATH, document, git
from provenance import digest, revision

FIELD_COMMIT = "d036febb5ee93534fc878c1437f571f1d9cc20a6"
# These commits mention pilot subjects but none imports the subject's rule.
MENTIONS = {
    "eb162ba6c68f2a87ca7e2373527801665cdac15d": ("manual_example_change", {"known_present"}, 2),
    "7fb76acd48744e2812539aa61b8ed7cb0a01a2f6": ("comparison_only", set(), 1),
    "314046005a9a2470c0ee912efd9689f70a73afac": ("duplicate_label_discussion", set(), 1),
}


def snapshot(commit):
    sites = document(commit, PATH)["sites"]
    rows = {r["name"]: r for r in sites}
    if len(rows) != len(sites):
        raise ValueError("ambiguous name in pilot history")
    return rows


def delta(before, after):
    return {k for k in before.keys() | after.keys()
            if k not in before or k not in after or before[k] != after[k]}


def field_import(before, after, message):
    """Verify every changed row, so a mixed batch cannot support this inference."""
    if (before.keys() != after.keys()
            or "81 sites picked up their `regex_check` from upstream Sherlock" not in " ".join(message.split())):
        raise ValueError("missing field attribution or different membership")
    changed = {name for name in before if before[name] != after[name]}
    if len(changed) != 81 or any(
            delta(before[n], after[n]) != {"regex_check"} or "regex_check" in before[n]
            or not after[n].get("regex_check") for n in changed):
        raise ValueError("unexpected field import delta")
    return changed


def mentions(names):
    # Search complete literal names as leads only. Check each lead against its diff.
    items = git("log", "--no-notes", "-z", "--format=%H%x00%B", SOURCE).decode().split("\0")
    messages = dict(zip(items[:-1:2], items[1::2], strict=True))
    hits = {}
    for name in names:
        pattern = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.IGNORECASE)
        hits[name] = sorted(c for c, message in messages.items() if pattern.search(message))
    if Counter(c for found in hits.values() for c in found) != {c: v[2] for c, v in MENTIONS.items()}:
        raise ValueError("unreviewed pilot citation")
    evidence = {name: [] for name in names}
    for commit, (kind, fields, _) in MENTIONS.items():
        before, after = snapshot(commit + "^"), snapshot(commit)
        for name in names:
            if commit in hits[name]:
                if delta(before[name], after[name]) != fields:
                    raise ValueError("unexpected subject change in cited commit")
                evidence[name].append(dict(commit=commit, kind=kind))
    imported = field_import(snapshot(FIELD_COMMIT + "^"), snapshot(FIELD_COMMIT), messages[FIELD_COMMIT])
    return evidence, imported


def classify(trace, row, original, imported_field, citations, notice_sha256):
    expected_commits = [INITIAL, FIELD_COMMIT] if imported_field else [INITIAL]
    if (trace["first_commit"] != INITIAL or trace["disposition"] != "unresolved"
            or trace["changed_template"] or trace.get("citation_sha256")
            or row["upstream"] is not None or trace["upstream"] is not None
            or [c for c, _ in trace["rules"]] != expected_commits
            or trace["rules"][0][1] != revision(original, {})
            or trace["rules"][-1][1] != row["rule_revision"]):
        raise ValueError("stale or unreviewed pilot origin")
    evidence = dict(bundle_notice_sha256=notice_sha256, initial_revision=trace["rules"][0][1],
                    mentions=citations)
    if imported_field:
        evidence["field_import"] = dict(commit=FIELD_COMMIT, field="regex_check", source="sherlock")
    return dict(rule_revision=row["rule_revision"], decision="defer", upstream=None,
                reason="field_only" if imported_field else "bundle_only", first_commit=INITIAL,
                evidence=evidence, license_note=trace["license_note"])


def review(keys):
    """Return private per-ID review records for exactly the frozen 25-row pilot."""
    origins, tags = lineage22.verified_rows(), tags22.verified_rows()
    dual = sorted(k for k, t in tags.items() if t["scope"] == "remaining" and k in origins
                  and origins[k]["disposition"] == "unresolved")
    if len(dual) != 194 or list(keys) != dual[:25]:
        raise ValueError("expected first 25 dual-gap IDs in stable order")
    initial = document(INITIAL, PATH)
    notice = initial["_comment"]
    if "Generated from the Sherlock project" not in notice:
        raise ValueError("missing historical bundle attribution")
    original = snapshot(INITIAL)
    base = tags22.paired(tags22.FILES[0])
    names = [base[k][1]["name"] for k in dual[:25]]
    citations, imported = mentions(names)
    result = {}
    for key, name in zip(dual[:25], names, strict=True):
        site, row = base[key]
        if (row["disposition"] != "default" or tags[key]["rule_revision"] != row["rule_revision"]
                or revision(site, {}) != row["rule_revision"]):
            raise ValueError("pilot rule or disposition changed")
        result[key] = classify(origins[key], row, original[name], name in imported,
                               citations[name], digest(notice.encode()))
    return result
