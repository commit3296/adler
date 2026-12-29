"""Rebuild compatible bundles and review per-row provenance without any site requests."""

import argparse
from collections import Counter
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess

from compare import ROOT, unique_keys
from merge_audit import REVIEW, audit, check, read_json, restricted
from metadata import DATA, FILES

HERE = Path(__file__).resolve().parent
LEGACY_COMMIT = "87049b581c632a9fe3b59576fb975593b509e74b"
PREFIX = dict(zip(FILES, ("base", "wmn"), strict=True))
LEDGERS = {f: f.removesuffix(".json") + ".provenance.json" for f in FILES}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def row_id(filename, first_name):
    """Immutable within the input namespace. The original name survives renames."""
    return PREFIX[filename] + "-" + digest(first_name.lower().encode())[:24]


def revision(row, engines):
    # Input order within arrays matters. Administrative edits and spelling
    # changes to the display name alone do not change the rule.
    rule = {k: v for k, v in row.items() if k not in
            {"name", "source", "known_present", "popularity", "disabled_reason", "tags"}}
    rule["tags"] = sorted(tag for tag in row.get("tags", []) if not tag.startswith("source:"))
    if "engine" in row:
        rule["template"] = engines[row["engine"]]
    return digest(json.dumps(rule, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())


def strict_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("expected YYYY-MM-DD")
    return date.fromisoformat(value)


# The claim remains a compact ledger reference. Only reviewed, typed evidence
# can supply dates. Upstream, policy and synthetic checks have separate inputs.
EVIDENCE_KINDS = {
    "maintenance": ("metadata_review", "reviewed"),
    "validation": ("independent_review", "validated"),
}


def validate_claim(claim, kind, rule_revision, as_of, evidence_dir, *, subject, rosters=None):
    """Check a single binding. Full ledger builds also enforce the entire roster."""
    if kind not in EVIDENCE_KINDS:
        raise ValueError("unsupported evidence kind")
    expected = {"date", "evidence_sha256"}
    if kind == "validation":
        expected |= {"expires", "rule_revision"}
    if not isinstance(claim, dict) or set(claim) != expected:
        raise ValueError(f"invalid {kind} claim or missing evidence")
    observed = strict_date(claim["date"])
    if observed > as_of:
        raise ValueError("future review or validation date")
    reference = claim["evidence_sha256"]
    if not isinstance(reference, str) or not re.fullmatch("[a-f0-9]{64}", reference):
        raise ValueError("expected a SHA-256 evidence reference")
    record = _evidence_record(evidence_dir, reference, kind)
    if record["date"] != claim["date"] or record["subjects"].get(subject) != rule_revision:
        raise ValueError("missing subject, date or mismatched rule revision")
    if rosters is not None:
        if reference not in rosters:
            rosters[reference] = set(record["subjects"])
        rosters[reference].remove(subject)
    if kind == "validation":
        if claim["rule_revision"] != rule_revision:
            raise ValueError("validation applies to a different rule revision")
        expires = strict_date(claim["expires"])
        if record["expires"] != claim["expires"] or expires <= observed:
            raise ValueError("invalid validation interval")
        return "expired" if expires <= as_of else "current"
    return "reviewed"


def _evidence_record(evidence_dir, reference, kind):
    """Validate the signed-off review format before binding it to a ledger entry."""
    path = evidence_dir / (reference + ".json")
    if evidence_dir.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("missing or mismatched evidence file")
    content = path.read_bytes()
    if not content.strip() or digest(content) != reference:
        raise ValueError("empty or mismatched evidence file")
    record = json.loads(content.decode("utf-8"), object_pairs_hook=unique_keys)
    fields = {"schema_version", "kind", "date", "method", "outcome", "reviewer",
              "summary", "subjects"}
    if kind == "validation":
        fields.add("expires")
    if (not isinstance(record, dict) or set(record) != fields
            or type(record["schema_version"]) is not int or record["schema_version"] != 1
            or record["kind"] != kind
            or (record["method"], record["outcome"]) != EVIDENCE_KINDS[kind]
            or any(not isinstance(record[k], str) or not record[k].strip()
                   for k in ("reviewer", "summary"))):
        raise ValueError("invalid evidence record or inconsistent claim")
    subjects = record["subjects"]
    if (not isinstance(subjects, dict) or not subjects
            or any(not re.fullmatch(r"(base|wmn)-[0-9a-f]{24}", key)
                   or not isinstance(rev, str) or not re.fullmatch("[0-9a-f]{64}", rev)
                   for key, rev in subjects.items())):
        raise ValueError("missing subject or mismatched rule revision")
    return record


def identities(filename, rows, aliases):
    """Resolve names within one file only. An overlap never transfers identity."""
    if not isinstance(aliases, dict) or aliases.keys() - {row["name"] for row in rows}:
        raise ValueError("alias mapping must name an existing row")
    owners = {}
    for row in rows:
        name = row["name"]
        old = aliases.get(name, [])
        if not isinstance(old, list) or any(not isinstance(n, str) or not n.strip() for n in old):
            raise ValueError("invalid alias list")
        key = row_id(filename, old[0] if old else name)
        for label in [*old, name]:
            if label.lower() in owners:
                raise ValueError("ambiguous alias or current name")
            owners[label.lower()] = key
    return owners


def check_migration(filename, original, owners):
    for row in original:
        name = row["name"]
        if owners.get(name.lower()) != row_id(filename, name):
            raise ValueError(f"lost or reassigned legacy ID in {filename} for {name!r}")


def build(inputs, reviews, as_of, evidence_dir, *, legacy=None):
    if (set(reviews) != {"schema_version", "aliases", "maintenance", "validation"}
            or type(reviews["schema_version"]) is not int or reviews["schema_version"] != 1
            or set(reviews["aliases"]) != set(FILES)
            or not all(isinstance(reviews[field], dict) for field in ("maintenance", "validation"))):
        raise ValueError("invalid provenance review schema")
    base, extra = FILES
    trace = {"overlaps": {}, "canonical": {}}
    report = audit(inputs[base]["sites"], inputs[extra]["sites"], trace=trace)
    if any(report["restricted_lost_to_visible_base"].values()):
        raise ValueError("restriction missing in winning base record")
    owners = {}
    merged = {}
    for filename in FILES:
        rows = inputs[filename]["sites"]
        names = identities(filename, rows, reviews["aliases"][filename])
        if legacy is not None:
            check_migration(filename, legacy[filename]["sites"], names)
        owners[filename] = names
        for site in rows:
            name = site["name"]
            if filename == base or name not in trace["overlaps"]:
                merged[name] = names[name.lower()]

    output = {}
    seen = set()
    freshness = Counter(unknown=0, current=0, expired=0)
    dispositions = Counter()
    rosters = {}
    for filename in FILES:
        source = inputs[filename]
        engines = {**source.get("engines", {}), **inputs[base].get("engines", {})}
        entries = []
        for row in source["sites"]:
            name = row["name"]
            key = owners[filename][name.lower()]
            if key in seen:
                raise ValueError("stable ID collision")
            seen.add(key)
            upstream = {tag[7:].strip() for tag in row.get("tags", []) if tag.startswith("source:")}
            if "" in upstream or len(upstream) > 1 or (filename == extra and upstream != {"wmn"}):
                raise ValueError(f"conflicting upstream attribution for {key}")
            entry = {
                "id": key, "name": name, "rule_revision": revision(row, engines),
                "upstream": next(iter(upstream), None),
                "restricted": restricted(row),
                "disposition": "disabled" if row.get("disabled") else (
                    "restricted" if restricted(row) else "default"),
            }
            aliases = reviews["aliases"][filename].get(name)
            if aliases:
                entry["aliases"] = aliases
            if row.get("source"):
                entry["mirror_of"] = row["source"]
            if filename == extra and name in trace["overlaps"]:
                reason, winners = trace["overlaps"][name]
                entry["disposition"] = "overlap_" + reason
                entry["winner_ids"] = [merged[w] for w in winners]
            elif name in trace["canonical"]:
                entry["canonical_id"] = merged[trace["canonical"][name]]
            dispositions[entry["disposition"]] += 1
            state = "unknown"
            for kind in ("maintenance", "validation"):
                if key in reviews[kind]:
                    claim = reviews[kind][key]
                    status = validate_claim(claim, kind, entry["rule_revision"], as_of,
                                            evidence_dir, subject=key, rosters=rosters)
                    entry[kind] = claim
                    if kind == "validation":
                        state = status
            freshness[state] += 1
            entries.append(entry)
        output[filename] = entries
    if (reviews["validation"].keys() | reviews["maintenance"].keys()) - seen:
        raise ValueError("review refers to an unknown ID")
    if any(rosters.values()):
        raise ValueError("evidence roster includes unclaimed subjects")
    # merge_audit measures the raw files in isolation. Once joined to the
    # ledger, use the same claim-aware clock in every population.
    rows = [entry for ledger in output.values() for entry in ledger]
    report["raw"]["freshness_unknown"] = freshness["unknown"]
    for label, members in (("enabled", {"default", "restricted"}), ("listed", {"default"})):
        report[label]["freshness_unknown"] = sum(
            "validation" not in entry for entry in rows if entry["disposition"] in members)
    report["freshness"] = dict(freshness)
    report["dispositions"] = dict(dispositions)
    return output, report


def encode_ledger(filename, entries):
    # One line per row keeps review diffs local. Expiry status is computed at
    # inspection time so a rebuild never depends on the clock.
    lines = [json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
             for row in entries]
    return ('{"schema_version":1,"source":' + json.dumps(filename) + ',"rows":[\n'
            + ",\n".join(lines) + "\n]}\n").encode()


def assemble(source, entries):
    """Join the reviewed row order to the source rules and retain the legacy wire format."""
    rows = {s["name"]: s for s in source["sites"]}
    if len(entries) != len(rows) or {e["name"] for e in entries} != rows.keys():
        raise ValueError("source and provenance rows disagree")
    bundle = dict(source, sites=[rows[e["name"]] for e in entries])
    return (json.dumps(bundle, ensure_ascii=False, indent=2) + "\n").encode()


def legacy_inputs():
    return {filename: json.loads(subprocess.check_output(
        ["git", "cat-file", "blob", f"{LEGACY_COMMIT}:adler-core/data/{filename}"], cwd=ROOT),
        object_pairs_hook=unique_keys) for filename in FILES}


def run(output_dir, as_of):
    inputs = {f: read_json(DATA / f) for f in FILES}
    ledgers, report = build(inputs, read_json(HERE / "provenance_review.json"), as_of,
                            HERE / "evidence", legacy=legacy_inputs())
    check(report, read_json(REVIEW))
    reviewed = read_json(HERE / "input_review.json")
    if {f: digest((DATA / f).read_bytes()) for f in FILES} != reviewed:
        raise ValueError("registry input digests differ from reviewed sources")
    products = {}
    for filename in FILES:
        products[LEDGERS[filename]] = encode_ledger(filename, ledgers[filename])
        products[filename] = assemble(inputs[filename], ledgers[filename])
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        if any(output_dir.iterdir()):
            raise ValueError("output directory must be empty")
        for filename, payload in products.items():
            with (output_dir / filename).open("xb") as stream:
                stream.write(payload)
    else:
        for filename, payload in products.items():
            if (DATA / filename).read_bytes() != payload:
                raise ValueError(f"review changed rows in {filename}, regenerate into a temporary directory")
    return {"as_of": as_of.isoformat(), "raw": report["raw"]["entries"],
            "merged": report["merged"], "enabled": report["enabled"]["entries"],
            "default": report["listed"]["entries"], "base_default": report["review"]["base_default"]["entries"],
            "shadowed_enabled": report["enabled_lost_to_disabled_name"],
            "dispositions": report["dispositions"], "freshness": report["freshness"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generate-to", type=Path, help="write all four products into an empty directory instead of comparing")
    parser.add_argument("--as-of", type=strict_date, default=datetime.now(timezone.utc).date())
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.generate_to, args.as_of), indent=2, sort_keys=True))
    except (KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
