"""Second-review invariants for the stage 09 freeze. No generator or adapter imports."""
from collections import Counter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

SPLITS = ("development", "sealed")
SHAPES = {
    "both_body_kinds": [("body_present", "body_absent")],
    "one_body_kind": [("status_found", "body_absent"), ("body_present", "status_not_found")],
    "status_only": [("status_found", "status_not_found")],
    "redirect": [("status_found", "redirect_absent")],
    "username": [("body_username", "status_not_found"), ("json_username", "status_not_found")],
}
POLICY = {"present": "found", "absent": "not_found", "indeterminate": "uncertain"}


def require(condition, message):
    if not condition:
        raise ValueError(f"stage 09 review: {message}")


def digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode()).hexdigest()


def add_unique(values, value, field):
    require(value not in values, f"shared {field}")
    values.add(value)


def register(ids, value):
    require(re.fullmatch("[0-9a-f]{64}", value), "non-opaque identifier")
    add_unique(ids, value, "identifier")


def check_card(parent, name, ref, pending):
    """Inspect stipulated input literals only, never execute a signal evaluator."""
    card = parent["observations"][name]
    require(set(card) == {"body", "status", "final_url"} and type(card["status"]) is int,
            "observation envelope")
    template = parent["template"]
    host = urlsplit(template).hostname
    url = template.replace("{username}", name)
    require((card["status"] == 202) == pending, "withholding policy")
    if pending:
        require(card["body"] == f"[{host.split('.')[0]}]", "pending marker")
    else:
        signal = parent["signals"][int(ref == "absent")]
        kind = signal["kind"]
        if kind == "redirect_absent":
            url = f"https://{host}" + signal["fragment"]
            require(signal["fragment"].startswith("/") and card["status"] == 302, "redirect")
        elif kind == "json_username":
            _, namespace, field = signal["pointer"].split("/")
            require(json.loads(card["body"]) == {namespace: {field: name}}, "username body")
        elif kind.startswith("body_"):
            require(signal["text"].replace("{username}", name) in card["body"], "body marker")
        else:
            require(signal["codes"] == [card["status"]], "status card")
    require(card["final_url"] == url, "directory URL")


def sources(parents, ids):
    """Check the directory roster before consulting any primary labels."""
    public = json.loads(Path(__file__).with_name("cohort06.json").read_text(encoding="utf-8"))
    hosts = {urlsplit(p["template"]).hostname for p in public["sources"]}
    names = {u.casefold() for p in public["sources"] for u in p["observations"]}
    rules = {digest(p["signals"]) for p in public["sources"]}
    shapes = {split: set() for split in SPLITS}
    groups, withheld = Counter(), Counter()
    roster = {}
    for p in parents:
        register(ids, p["id"])
        group = p["split"], p["family"]
        groups[group] += 1
        kinds = tuple(s["kind"] for s in p["signals"])
        require(group[0] in SPLITS and kinds in SHAPES.get(group[1], ()), "signal family")
        shapes[group[0]].add(tuple(sorted(kinds)))
        add_unique(rules, digest(p["signals"]), "signal array")
        template = p["template"]
        require(re.fullmatch(r"https://[a-z0-9-]+\.invalid/[a-z0-9-]+/\{username\}", template),
                "directory template")
        host = urlsplit(template).hostname
        add_unique(hosts, host, "directory host")
        require(set(p["directory"]) == set(POLICY) and
                set(p["directory"].values()) == set(p["observations"]), "directory roster")
        require(p["withheld"] in ([], ["present"], ["absent"]), "withheld reference")
        withheld.update((group, ref) for ref in p["withheld"])
        for ref, name in p["directory"].items():
            add_unique(names, name.casefold(), "username")
            require(re.fullmatch("u[0-9a-f]{16}", name), "username format")
            expected = "uncertain" if ref in p["withheld"] else POLICY[ref]
            check_card(p, name, ref, expected == "uncertain")
            roster[p["id"], ref] = (p, name, expected)

    cells = set(product(SPLITS, SHAPES))
    require(groups == dict.fromkeys(cells, 4), "parent balance")
    require(withheld == dict.fromkeys(product(cells, ("present", "absent")), 1),
            "withholding balance")
    return roster, len(shapes["development"] & shapes["sealed"])


def primaries(rows, roster, ids):
    by_id = {}
    for row in rows:
        register(ids, row["id"])
        parent = roster.pop((row["parent"], row["reference"]), None)
        require(parent, "repeated or unknown primary")
        p, name, expected = parent
        fixture = dict(p["observations"][name], username=name, signals=p["signals"])
        require(row["family"] == p["family"] and row["split"] == p["split"], "primary group")
        require(row["id"] == digest([p["id"], name]), "primary identity")
        require(row["expected"] == expected, "primary policy")
        require(digest(row["fixture"]) == row["fixture_sha256"] == digest(fixture),
                "primary fixture binding")
        by_id[row["id"]] = row
    require(not roster, "primary coverage")
    return by_id


def controls(expected):
    """Input (kind, reason) pairs, then required verdict, reason and issue."""
    found, absent = ("found", None), ("not_found", None)
    original = expected, "inconclusive_evidence" if expected == "uncertain" else None
    conflict = "uncertain", "invalid_saved_outcome", "conflict"
    invalid = "uncertain", "invalid_saved_outcome", "invalid_reason"
    return {
        "intact": ([original], *original, None),
        "duplicate": ([original, original], *original, "duplicate"),
        "conflict": ([found, absent], *conflict),
        "conflict_reversed": ([absent, found], *conflict),
        "found_with_reason": ([("found", "deadline")], *invalid),
        "not_found_with_reason": ([("not_found", "deadline")], *invalid),
        "missing_reason": ([("uncertain", None)], *invalid),
        "explicit_uncertainty": ([("uncertain", "deadline")], "uncertain", "deadline", None),
        "missing_row": ([], None, None, None),
    }


def verify_scan(source, scan, pairs):
    """Only outcomes and their summary may vary between a parent's saved controls."""
    fixture = source["fixture"]
    rows = scan["outcomes"]
    header = dict(scan_id="case", created_at_ms=1798416000000, schema_version=5,
                  username=fixture["username"], site_count=1, elapsed_ms=1,
                  summary={k: sum(kind == k for kind, _ in pairs) for k in POLICY.values()})
    require(digest({k: v for k, v in scan.items() if k != "outcomes"}) == digest(header),
            "saved scan metadata")
    require(len(rows) == len(pairs), "saved row count")
    for row, (kind, reason) in zip(rows, pairs):
        expected = dict(site=source["parent"], url=fixture["final_url"], elapsed_ms=1,
                        evidence=[], kind=kind)
        if reason is not None:
            expected["reason"] = reason
        require(digest(row) == digest(expected), "saved row content")


def check(data, primary, variants):
    ids = set()
    roster, shared = sources(data["parents"], ids)
    by_id = primaries(primary, roster, ids)
    require(set(variants) == {"saved", "accounting"}, "variant groups")
    intact = {}
    for batch, state in (("saved", "returned"), ("accounting", "missing")):
        for child in variants[batch]:
            register(ids, child["id"])
            source = by_id.get(child["primary_id"])
            require(source and all(source[k] == child[k]
                                   for k in ("split", "parent", "family", "reference")),
                    "variant group")
            variant = child["variant"]
            require(child["id"] == digest([source["id"], variant]), "variant identity")
            fixture = child["fixture"]
            require(digest(fixture) == child["fixture_sha256"], "variant fixture binding")
            if batch == "saved":
                specs = controls(source["expected"])
                require(variant in specs, "saved variant")
                pairs, verdict, reason, issue = specs[variant]
                verify_scan(source, fixture, pairs)
                if variant == "intact":
                    intact[source["id"]] = dict(drop_reply_for=child["id"],
                                                source_sha256=child["fixture_sha256"])
            else:
                require(variant == "missing_output" and fixture == intact.get(source["id"]),
                        "missing output binding")
                verdict = reason = issue = None
            require((child["expected"], child["expected_reason"], child["expected_issue"],
                     child["expected_state"]) == (verdict, reason, issue, state), "variant policy")
    counts = {name: len(rows) for name, rows in variants.items()}
    # IDs bind the source/variant pair and are globally unique.
    require(counts == {"saved": 1080, "accounting": 120}, "variant coverage")
    return dict(parents=len(data["parents"]), primary=len(primary), shared_shapes=shared, **counts)
