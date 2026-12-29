"""Stage 06. Check the frozen pilot for local topic evidence without changing any rule."""
import metadata23
import tags22
from merge_audit import fingerprint, read_json
from provenance import DATA, FILES, HERE, revision

PILOT = "b7c0b6c7d3132eab4903298c852a69eba5d2ef4867fa73b2255caeef96f9291b"
DEDUP = "314046005a9a2470c0ee912efd9689f70a73afac"


def alias_proposal(target, alias, seed, dedup, roles, engines):
    """A same-license, explicitly linked duplicate can justify a topic proposal only."""
    site, row = target
    duplicate, ledger = alias
    old = seed[duplicate["name"]]
    parked = dedup[duplicate["name"]]
    reason = "duplicate of " + site["name"]
    if (ledger["rule_revision"] != revision(duplicate, engines)
            or ledger.get("canonical_id") != row["id"] or ledger["disposition"] != "disabled"
            or ledger["upstream"] != "maigret" or ledger["restricted"] or row["restricted"]
            or old.get("disabled") or not parked.get("disabled") or not duplicate.get("disabled")
            or parked.get("disabled_reason") != reason or duplicate.get("disabled_reason") != reason
            or any(s["url"] != site["url"] for s in
                   [duplicate, old, parked, seed[site["name"]], dedup[site["name"]]])):
        raise ValueError("unverified historical alias")
    topics = tags22.descriptive(duplicate)
    if (topics != ["links"] or roles.get("links") != "topic"
            or any(tags22.descriptive(s) != topics for s in [old, parked])):
        raise ValueError("unreviewed alias topic")
    return dict(alias_id=ledger["id"], rule_revision=ledger["rule_revision"],
                first_tag=metadata23.IMPORT, dedup=DEDUP, topics=topics)


def classify(target, gap, supplementary, roles, engines, proposal=None):
    site, row = target
    if (row["rule_revision"] != gap["rule_revision"] or row["upstream"] is not None
            or gap["scope"] != "remaining" or site.get("tags") or gap["history_pair"]
            or gap["history_name"] or row["disposition"] != "default"
            or row["rule_revision"] != revision(site, engines[0])):
        raise ValueError("stale pilot tag gap")
    match = gap["supplementary_match"]
    references = gap["supplementary_evidence"]
    evidence = dict(tag_review_sha256=metadata23.sha(gap), supplementary_match=match)
    reason = "no_local_topic_evidence"
    if references:
        if len(references) != 1 or match not in ("both", "name_only"):
            raise ValueError("ambiguous supplementary match")
        key, = references
        other, ledger = supplementary[key]
        tags = tags22.descriptive(other)
        if (metadata23.sha(tags) != references[key] or ledger["winner_ids"] != [row["id"]]
                or ledger["disposition"] != "overlap_" + match
                or ledger["rule_revision"] != revision(other, engines[1])):
            raise ValueError("stale supplementary evidence")
        # Tags are part of the revision. Check the underlying rules separately.
        evidence.update(supplementary_revision=ledger["rule_revision"],
                        same_rule_without_tags=revision(dict(site, tags=[]), engines[0])
                        == revision(dict(other, tags=[]), engines[1]),
                        supplementary_topic_count=sum(roles[tag] == "topic" for tag in tags))
        reason = ("separate_registry_identity_and_license" if match == "both"
                  else "name_only" if evidence["supplementary_topic_count"] else "name_only_no_topic")
    elif match != "none":
        raise ValueError("missing supplementary reference")
    if gap["history_template"] != (proposal and proposal["first_tag"]):
        raise ValueError("unreviewed historical template")
    if proposal:
        evidence["base_alias"] = proposal
        reason = "base_alias_requires_review"
    return dict(rule_revision=row["rule_revision"], decision="defer", reason=reason, evidence=evidence,
                proposed_topics=proposal["topics"] if proposal else [])


def review(keys):
    if len(keys) != 25 or list(keys) != sorted(set(keys)) or fingerprint(keys) != PILOT:
        raise ValueError("expected the frozen 25-ID topic pilot in stable order")
    gaps = tags22.verified_rows()
    base, supplementary = map(tags22.paired, FILES)
    engines = [read_json(DATA / name).get("engines", {}) for name in FILES]
    tokens = {tag for rows in (base, supplementary) for site, _ in rows.values()
              for tag in site.get("tags", [])}
    roles = metadata23.dictionary(read_json(HERE / "taxonomy23.json"), tokens)
    if metadata23.sha(roles) != read_json(metadata23.EVIDENCE / "stage05/metadata.json")["dictionary_sha256"]:
        raise ValueError("stale topic dictionary")
    aliases = [pair for pair in base.values() if pair[1].get("canonical_id") in keys]
    if len(aliases) != 1:
        raise ValueError("changed pilot alias membership")
    alias, = aliases
    key = alias[1]["canonical_id"]
    proposal = alias_proposal(base[key], alias, metadata23.snapshot(metadata23.IMPORT, FILES[0]),
                              metadata23.snapshot(DEDUP, FILES[0]), roles, engines[0])
    return {k: classify(base[k], gaps[k], supplementary, roles, engines, proposal if k == key else None)
            for k in keys}
