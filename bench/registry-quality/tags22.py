"""Review non-source tag gaps from local records. Never copy between registries."""
import argparse
from collections import Counter, defaultdict
import json

from provenance import DATA, FILES, HERE, LEDGERS, digest, read_json
from review22 import canonical

RECEIPT = HERE / "tags22.json"
SCOPES = ("remaining", "blocked", "disabled")
GROUPS = ("untagged", "source_only")
BLOCKS = {"block_plaintext", "quarantine_constraint"}


def descriptive(site):
    """Includes operational tags. This is the audit denominator, not a category count."""
    return sorted(tag for tag in site.get("tags", []) if not tag.startswith("source:"))


def paired(filename):
    sites = read_json(DATA / filename)["sites"]
    ledger = read_json(DATA / LEDGERS[filename])["rows"]
    rows = {}
    for site, entry in zip(sites, ledger, strict=True):
        if entry["id"] in rows or site["name"] != entry["name"]:
            raise ValueError("ambiguous tag review ledger binding")
        rows[entry["id"]] = (site, entry)
    return rows


def historical_tags(history):
    """First tagged local snapshots by exact pair and by individual component."""
    pairs, names, templates = {}, {}, {}
    for commit, document in history:
        for site in document["sites"]:
            if descriptive(site):
                name, url = site["name"], site["url"]
                pairs.setdefault((name, url), commit)
                names.setdefault(name, commit)
                templates.setdefault(url, commit)
    return pairs, names, templates


def classify(base, supplementary, policy, history):
    pairs, names, templates = historical_tags(history)
    by_name, by_url = defaultdict(set), defaultdict(set)
    for key, (site, _) in supplementary.items():
        if not descriptive(site):
            raise ValueError("unreviewed supplementary tag gap")
        by_name[site["name"].lower()].add(key)
        by_url[site["url"]].add(key)

    gaps = {}
    for key, (site, entry) in base.items():
        if descriptive(site):
            continue
        tags = site.get("tags", [])
        if tags != (["source:" + entry["upstream"]] if entry["upstream"] else []):
            raise ValueError("unreconciled gap attribution")
        decision = policy.get(key)
        if decision and decision[:2] != [entry["rule_revision"], entry["disposition"]]:
            raise ValueError("stale policy binding")
        scope = entry["disposition"]
        if scope == "default":
            scope = "blocked" if decision and BLOCKS.intersection(decision[2:]) else "remaining"
        if scope not in SCOPES:
            raise ValueError("unreviewed tag gap membership")

        name, url = site["name"], site["url"]
        # Raw matches are evidence leads only. Disabled URLs do not participate
        # in merge selection. A name and template can also point at different IDs.
        named, linked = by_name.get(name.lower(), set()), by_url.get(url, set())
        if named & linked:
            match = "both"
        elif named and linked:
            match = "split"
        elif named:
            match = "name_only"
        elif linked:
            match = "template_only"
        else:
            match = "none"
        references = {other: digest(canonical(descriptive(supplementary[other][0])))
                      for other in sorted(named | linked)}
        if (name, url) in pairs:
            reason = "historical_tag_requires_current_support"
        elif match == "both":
            reason = "separate_registry_identity_and_license"
        elif match != "none":
            reason = "partial_or_split_match"
        elif name in names or url in templates:
            reason = "historical_name_or_template_only"
        else:
            reason = "no_local_tag_evidence"
        gaps[key] = dict(
            scope=scope, group="source_only" if tags else "untagged",
            rule_revision=entry["rule_revision"], canonical_id=entry.get("canonical_id"),
            upstream=entry["upstream"], disposition="unresolved", reason=reason,
            history_pair=pairs.get((name, url)), history_name=names.get(name),
            history_template=templates.get(url), supplementary_match=match,
            supplementary_evidence=references,
        )
    return dict(sorted(gaps.items(), key=lambda item: (SCOPES.index(item[1]["scope"]), item[0])))


def review():
    from lineage22 import history
    return classify(paired(FILES[0]), paired(FILES[1]), read_json(HERE / "review21.json"), history())


def summary(rows):
    """No category corrections in this batch. Freeze the full roster behind totals."""
    batches = {}
    for scope in SCOPES:
        batches[scope] = {}
        for group in GROUPS:
            batch = {k: v for k, v in rows.items() if (v["scope"], v["group"]) == (scope, group)}
            batches[scope][group] = dict(
                before=len(batch), after=sum(v["disposition"] == "unresolved" for v in batch.values()),
                supplementary_matches=Counter(v["supplementary_match"] for v in batch.values()),
                roster_sha256=digest(canonical(batch)),
            )
    if sum(b["before"] for scope in batches.values() for b in scope.values()) != len(rows):
        raise ValueError("unreconciled tag review batch")
    return dict(schema_version=1, rows=len(rows), batches=batches,
                groups=Counter(v["group"] for v in rows.values()),
                reasons=Counter(v["reason"] for v in rows.values()),
                attribution_overlap=sum(v["upstream"] is None for v in rows.values()),
                history_matches={field: sum(bool(v[field]) for v in rows.values())
                                 for field in ("history_pair", "history_name", "history_template")})


def verified_rows():
    rows = review()
    if canonical(summary(rows)) != canonical(read_json(RECEIPT)):
        raise ValueError("tag review membership or evidence changed")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="require the frozen tag review")
    args = parser.parse_args()
    print(json.dumps(summary(verified_rows() if args.check else review()), indent=2, sort_keys=True))
