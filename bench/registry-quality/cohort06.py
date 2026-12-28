"""Frozen synthetic directories, response controls and saved-report fixtures.

No network, actual handles, captures, Adler predictions or registry examples.
The directory is the reference. The observation cards and integrity policy
are separate inputs. One source supplies a complete matrix in one split.
"""
import hashlib
import itertools
import json
from pathlib import Path
from urllib.parse import urlsplit

from audit21_catalog import family
from compare import unique_keys

MANIFEST = Path(__file__).with_suffix(".json")
LOCK = "fba1665954c31a73e2774ecebf7a47b8ba4902f3ee742a292938d041c000810a"
FAMILIES = ("both_body_kinds", "one_body_kind", "status_only", "redirect", "username")
SPLITS = ("development", "sealed")
REFERENCES = ("present", "absent", "indeterminate")
CONDITIONS = ("clean", "missing", "invalid", "conflict", "undated", "interrupted")
VARIANTS = {"order": ("present", "conflict"), "duplicate": ("present", "clean"),
            "reuse": ("present", "clean"), "schema": ("absent", "clean")}


def sha256(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def read_manifest(path=MANIFEST):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)


def intersections(sources):
    """Check every shared input dimension, including cross-family links."""
    buckets = {split: {"source_group": set(), "template": set(), "signals": set(),
                       "username": set(), "fixture": set()} for split in SPLITS}
    for source in sources:
        sets = buckets[source["split"]]
        for key in ("source_group", "template"):
            sets[key].add(source[key])
        sets["signals"].add(sha256(source["signals"]))
        sets["username"].update(source["observations"])
        sets["fixture"].update(sha256(card) for card in source["observations"].values())
    left, right = (buckets[key] for key in SPLITS)
    return {key: sorted(values & right[key]) for key, values in left.items()}


def _control(source, username):
    card = source["observations"][username]
    template = source["template"]
    return {"signals": source["signals"], "username": username, "status": card["status"],
            "final_url": card.get("final_url", template.replace("{username}", username)),
            "body": card["body"], "template": template}


def _fixture(source, username, condition, variant):
    card = source["observations"][username]
    row = {"site": source["source_group"], "elapsed_ms": 1,
           "url": source["template"].replace("{username}", username),
           "kind": card["kind"], "evidence": [card["evidence"]],
           "confidence": {"score": 0, "label": "low", "origin": "fresh",
                          "observation_id": f"synthetic-{username}"}}
    if card["kind"] == "uncertain":
        row["reason"] = {"other": "no conclusive observation"}
    rows = [row]
    if condition in ("missing", "invalid", "interrupted"):
        row.update(kind="uncertain", evidence=[])
        row.pop("reason", None)
        if condition == "invalid":
            row["site"] = ""
            row["reason"] = {"other": "invalid synthetic payload"}
        if condition == "interrupted":
            row["reason"] = "scheduler_closed"
    elif condition == "conflict":
        row.pop("reason", None)
        rows = [dict(row, kind=kind, evidence=[f"{source['family']} observation {index}"])
                for index, kind in enumerate(("found", "not_found"))]
    if variant == "order":
        rows.reverse()
    elif variant == "duplicate":
        rows.append(dict(row))
    elif variant == "reuse":
        row["confidence"]["origin"] = "reused"
    scan = {"scan_id": "case", "username": username, "site_count": len(rows),
            "elapsed_ms": len(rows), "outcomes": rows,
            "summary": {kind: sum(r["kind"] == kind for r in rows)
                        for kind in ("found", "not_found", "uncertain")}}
    if condition != "undated":
        scan.update(created_at_ms=1798416000000, schema_version=1 if variant == "schema" else 5)
    return scan


def _expand(data):
    for source in data["sources"]:
        base = {key: source[key] for key in ("family", "split", "source_group")}
        matrix = itertools.product(REFERENCES, CONDITIONS)
        variants = [(None, cell) for cell in matrix] + list(VARIANTS.items())
        for variant, (reference, condition) in variants:
            username = source["directory"][reference]
            fixture = _fixture(source, username, condition, variant)
            parent = f"{source['source_group']}-{reference}-{condition}"
            yield dict(base, id=parent if not variant else f"{parent}-{variant}",
                       reference=reference, condition=condition, variant=variant,
                       parent=parent if variant else None, disputed=False, exclusion=None,
                       expected=data["policy"][condition][reference], fixture=fixture,
                       fixture_sha256=sha256(fixture))


def _validate_sources(data):
    sources = data["sources"]
    required = set(itertools.product(SPLITS, FAMILIES))
    if len(sources) != len(required) or {(s["split"], s["family"]) for s in sources} != required:
        raise ValueError("one source per family and split required")
    if len({s["source_group"] for s in sources}) != len(sources):
        raise ValueError("duplicate source group")
    if any(intersections(sources).values()):
        raise ValueError("source lineage crosses splits")
    for source in sources:
        if family(source["signals"]) != source["family"]:
            raise ValueError("signals do not match declared family")
        directory = source["directory"]
        usernames = set(directory.values())
        if (set(directory) != set(REFERENCES) or len(usernames) != len(REFERENCES)
                or usernames != set(source["observations"])):
            raise ValueError("missing or ambiguous directory reference")
        controls = [_control(source, name) for name in sorted(usernames)]
        if len({(row["status"], row["body"], row["final_url"]) for row in controls}) != 3:
            raise ValueError("identical source responses")
        for control in controls:
            for url in (control["template"], control["final_url"]):
                parsed = urlsplit(url)
                if parsed.scheme != "https" or not (parsed.hostname or "").endswith(".invalid"):
                    raise ValueError("only synthetic .invalid URLs are permitted")
        if sha256(controls) != source["controls_sha256"]:
            raise ValueError("control inputs changed")


def validate(data):
    _validate_sources(data)
    cases = list(_expand(data))
    digests = {case["id"]: case["fixture_sha256"] for case in cases}
    if len(set(digests.values())) != len(cases) or digests != data["fixture_sha256"]:
        raise ValueError("duplicate, missing or changed saved fixture")
    if sha256(data) != LOCK:
        raise ValueError("unreviewed changes to labels, provenance or policy")
    return cases


def load_cases():
    return validate(read_manifest())


def controls():
    """One pristine response per directory entry. Variants share their parent."""
    data = read_manifest()
    groups = {s["source_group"]: s for s in data["sources"]}
    out = []
    for row in validate(data):
        if row["condition"] == "clean" and row["variant"] is None:
            observation = _control(groups[row["source_group"]], row["fixture"]["username"])
            stable = {k: row[k] for k in ("id", "family", "split", "source_group",
                                         "reference", "expected", "fixture_sha256")}
            out.append(dict(stable, **observation))
    return out
