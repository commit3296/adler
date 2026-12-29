"""Verify the v0.23 metadata sidecars from pinned Git inputs, without network access."""
import argparse
from collections import Counter
import json

from baseline23 import SOURCE as BASE, cases, inputs
from compare import ROOT
from filters22 import inventory
from lineage22 import BASE as PREVIOUS, document, git, verified_rows
from provenance import DATA, FILES, HERE, digest, read_json, revision
from review22 import canonical
from tags22 import BLOCKS, descriptive, paired

IMPORT = "e583373629793b5c47d11f6caea5bbdc820a056f"
RETAG = "f58aab095ffa1218d5f5c4b1f9af2b5924fbcad1"
SEED = "c8e7eaed0bd7e3e359f03973374d9b53fdf5a66c"
REVIEW = dict(schema_version=1, commit=BASE, reviewer="Codex offline metadata review",
              review_date="2026-12-29")
EVIDENCE = ROOT / "docs/evidence/v0.23.0"
ROLES = {"topic", "ambiguous_code", "geography", "operational", "source", "content_advisory", "unknown"}


def pinned(path):
    content = git("show", f"{BASE}:{path}")
    if content != (ROOT / path).read_bytes():
        raise ValueError(f"requires separate delta review for {path}")
    return digest(content)


def sha(value):
    return digest(canonical(value))


def catalog():
    """v0.21 and v0.22 share these bytes. Bind decisions to both ID and effective rule."""
    if git("rev-list", "--first-parent", f"{PREVIOUS}..{BASE}", "--", "adler-core/data"):
        raise ValueError("historical lineage requires extension through the new data changes")
    sources = inputs()
    inventory22 = inventory()
    rows = {}
    for f in FILES:
        engines = read_json(DATA / f).get("engines", {})
        for key, (site, row) in paired(f).items():
            if key in rows or row["rule_revision"] != revision(site, engines):
                raise ValueError("duplicate or stale metadata binding")
            rows[key] = site, row
    filters = [[flags, sorted(keys)] for flags, keys in cases(inventory22)]
    return rows, dict(filters=len(filters), memberships_sha256=sha(filters),
                      inputs_sha256=sha(sources), selection_changes=0, revision_changes=0)


def origins(rows, traces):
    blanks = {k for k, (_, r) in rows.items() if r["upstream"] is None}
    if blanks != traces.keys():
        raise ValueError("origin cohort does not reconcile")
    decisions = {}
    for key, trace in traces.items():
        site, row = rows[key]
        if trace["rule_revision"] != row["rule_revision"]:
            raise ValueError("stale origin review")
        if trace["disposition"] == "unresolved":
            continue
        if (trace["disposition"] != "confirmed" or trace["upstream"] != "sherlock"
                or trace["rules"] != [(trace["first_commit"], row["rule_revision"])]
                or trace["changed_template"] or not trace.get("citation_sha256")):
            raise ValueError("unsupported attribution")
        decisions[key] = dict(**trace, review=REVIEW, decision="accept_local_import_evidence",
                              ledger_change="deferred_pending_maintainer_review",
                              tag_gap=not descriptive(site))
    return decisions


def dictionary(data, tokens):
    roles = data["roles"]
    if data["schema_version"] != 1 or roles.keys() != ROLES:
        raise ValueError("unknown dictionary contract")
    lookup = {tag: role for role, tags in roles.items() for tag in tags}
    if set(lookup) != tokens or sum(map(len, roles.values())) != len(lookup):
        raise ValueError("missing, extra or ambiguous dictionary membership")
    return lookup


def codes(tags):
    return (sorted(t for t in tags if len(t) == 2),
            sorted(t[7:] for t in tags if t.startswith("region:")))


def snapshot(commit, filename):
    sites = document(commit, "adler-core/data/" + filename)["sites"]
    index = {s["name"]: s for s in sites}
    if len(index) != len(sites):
        raise ValueError("ambiguous historical name")
    return index


def differences(rows, imported, retagged):
    decisions = {}
    for key, (site, row) in rows.items():
        bare, regions = codes(site.get("tags", []))
        if not bare or not regions or bare == regions:
            continue
        name = site["name"]
        if (row["upstream"] != "maigret"
                or codes(imported[name]["tags"]) != (bare, [])
                or codes(retagged[name]["tags"]) != (bare, regions)):
            raise ValueError("unexpected tag history")
        overlap = bool(set(bare) & set(regions))
        decisions[key] = dict(rule_revision=row["rule_revision"], bare=bare, regions=regions,
                              decision="retain_partial" if overlap else "defer_disjoint",
                              reason="Different sources. No evidence for equating these vocabularies.")
    return decisions


def ranked(pairs, seed, accepted):
    original = {name: s["popularity"] for name, s in seed.items() if "popularity" in s}
    current = {s["name"]: s["popularity"] for s, _ in pairs.values() if "popularity" in s}
    if canonical(original) != canonical(current):
        raise ValueError("rank differs from reviewed seed")
    return {key: dict(rank=site["popularity"], revision=row["rule_revision"],
                      source=row["upstream"], local_import=key in accepted,
                      disposition=row["disposition"], seed_commit=SEED, seeded_on="2026-05-27",
                      decision="retain_curated_rank", last_independent_review=None)
            for key, (site, row) in pairs.items() if "popularity" in site}


def counts(rows, lookup):
    tags = [{lookup[t] for t in s.get("tags", [])} for s, _ in rows.values()]
    return dict(rows=len(tags), with_region=sum("geography" in roles for roles in tags),
                without_non_source=sum(roles <= {"source"} for roles in tags),
                without_topic=sum("topic" not in roles for roles in tags),
                heuristic_gap=sum(roles <= {"operational", "ambiguous_code", "geography", "source"}
                                  for roles in tags))


def receipts():
    rows, binding = catalog()
    notices = {f: pinned(f) for f in ("LICENSE", "NOTICE.md", "LICENSE-CC-BY-SA-4.0")}
    traces = verified_rows()
    accepted = origins(rows, traces)
    gaps = {k for k, (site, _) in rows.items() if not descriptive(site)}
    pending = traces.keys() - accepted.keys()
    stage04 = dict(**REVIEW, binding=binding, notices=notices, shipping_blanks=len(traces),
                   accepted_local_imports=len(accepted), unresolved=len(pending),
                   by_import=Counter(d["first_commit"] for d in accepted.values()),
                   awaiting_maintainer=len(accepted), ledger_changes=0,
                   accepted_with_tag_gap=len(accepted.keys() & gaps), distinct_open=len(pending | gaps),
                   accepted_sha256=sha(accepted), unresolved_sha256=sha({k: traces[k] for k in pending}))

    tokens = {t for site, _ in rows.values() for t in site.get("tags", [])}
    lookup = dictionary(read_json(HERE / "taxonomy23.json"), tokens)
    differences_by_id = differences(rows, snapshot(IMPORT, FILES[0]), snapshot(RETAG, FILES[0]))
    if git("show", "-s", "--format=%as", SEED).decode().strip() != "2026-05-27":
        raise ValueError("unexpected rank seed date")
    ranks = {}
    for f in FILES:
        ranks.update(ranked(paired(f), snapshot(SEED, f), accepted))
    default = {k: pair for k, pair in rows.items() if pair[1]["disposition"] == "default"}
    policy = read_json(HERE / "review21.json")
    remaining = {k: pair for k, pair in default.items() if not BLOCKS.intersection(policy.get(k, [])[2:])}
    visible = [rank for k, rank in ranks.items() if k in default]
    stage05 = dict(**REVIEW, binding=binding, tokens=len(lookup), roles=Counter(lookup.values()),
                   dictionary_sha256=sha(lookup), imported=IMPORT, retagged=RETAG,
                   differences=Counter(d["decision"] for d in differences_by_id.values()),
                   differences_sha256=sha(differences_by_id), ranks_sha256=sha(ranks),
                   rank_seed=SEED, raw_ranked=len(ranks), default_ranked=len(visible),
                   default_rank_missing_source=sum(r["source"] is None for r in visible),
                   default_rank_confirmed_imports=sum(r["local_import"] for r in visible),
                   default_rank_cutoffs={str(n): sum(r["rank"] <= n for r in visible)
                                         for n in (5, 10, 25, 50, 100, 500)},
                   populations={scope: counts(subset, lookup) for scope, subset in
                                (("raw", rows), ("default", default), ("remaining", remaining))})
    return {"stage04": stage04, "stage05": stage05}


def verify(actual, expected, readme):
    if canonical(actual) != canonical(expected):
        raise ValueError("metadata review differs from frozen receipts")
    stage = actual["stage05"]
    if f'{stage["default_ranked"]} ranked entries' not in readme:
        raise ValueError("README rank count differs from review")
    scope = stage["populations"]
    for key in ("raw", "default"):
        phrase = "{with_region:,} of {rows:,} ".format(**scope[key]) + key
        if phrase not in readme:
            raise ValueError("README regional population differs from review")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    actual = receipts()
    if args.check:
        verify(actual, {stage: read_json(EVIDENCE / stage / "metadata.json") for stage in actual},
               (ROOT / "README.md").read_text())
    print(json.dumps(actual, sort_keys=True, indent=2))
