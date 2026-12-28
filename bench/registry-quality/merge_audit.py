"""Audit bundled restrictions, overlap decisions and actual CLI membership offline."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

from compare import unique_keys
from metadata import DATA, FILES, summarize

REVIEW = Path(__file__).with_name("merge_review.json")


def restricted(site):
    return any(tag.strip().lower() == "nsfw" for tag in site.get("tags", []))


def by_name(rows):
    index = {site["name"].lower(): site for site in rows}
    if len(index) != len(rows):
        raise ValueError("ambiguous case-insensitive registry names")
    return index


def fingerprint(items):
    data = json.dumps(sorted(items), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def coverage(rows):
    if not rows:
        return {"entries": 0}
    counts = summarize({"sites": rows})
    keys = ("entries", "tags_missing", "source_tag_missing", "source_tag_multiple",
            "source_maigret", "source_sherlock", "source_wmn", "source_other",
            "known_present_missing", "known_present_blue_only", "freshness_unknown")
    tags = [site.get("tags", []) for site in rows]
    ranks = Counter(site["popularity"] for site in rows if "popularity" in site)

    def source_tag(tag):
        return tag.startswith("source:") and bool(tag[7:].strip())

    return {
        **{k: counts[k] for k in keys},
        "source_tags_only": sum(bool(labels) and all(map(source_tag, labels)) for labels in tags),
        "mirror_reference": sum(bool(site.get("source")) for site in rows),
        "ranked": sum(ranks.values()),
        "distinct_ranks": len(ranks),
        "unranked": len(rows) - sum(ranks.values()),
        "shared_rank_entries": sum(n for n in ranks.values() if n > 1),
    }


def coverage_table(report):
    """Render the current cohort table, keeping the original release audit intact."""
    columns = [report[key] for key in ("raw", "enabled", "listed")]
    labels = {
        "entries": "Entries",
        "source_maigret": "Maigret tag only among source labels",
        "source_wmn": "WhatsMyName tag only among source labels",
        "source_sherlock": "Sherlock tag only among source labels",
        "source_other": "Other single source",
        "source_tag_multiple": "Multiple source labels",
        "source_tag_missing": "No source label",
        "mirror_reference": "Mirror reference",
        "tags_missing": "No tags",
        "source_tags_only": "Source tags without other tags",
        "known_present_missing": "No positive example",
        "known_present_blue_only": "Only the example `blue`",
        "freshness_unknown": "Unknown verification date",
        "ranked": "Ranked entries",
        "unranked": "Unranked entries",
        "distinct_ranks": "Distinct rank values",
        "shared_rank_entries": "Entries sharing a rank",
    }
    lines = ["| Metadata | Raw | Enabled | Default |", "| --- | ---: | ---: | ---: |"]
    for key, label in labels.items():
        cells = []
        for cohort in columns:
            count = cohort.get(key, 0)
            total = cohort["entries"]
            if key in {"ranked", "source_tag_missing"} and total:
                cells.append(f"{count:,} ({count / total:.1%})")
            else:
                cells.append(f"{count:,}")
        lines.append("| " + " | ".join([label, *cells]) + " |")
    return "\n".join(lines)


def membership(rows, actual, label):
    expected = sorted(site["name"] for site in rows)
    if actual is not None and sorted(actual) != expected:
        raise ValueError(f"{label} listing differs from the loader output")
    return {"entries": len(expected), "names_sha256": fingerprint(expected)}


def audit(base, supplement, listed_names=None, *, enabled_names=None, base_names=None, trace=None):
    """Check the raw labels independently, so a runtime fallback cannot hide a lost tag."""
    by_name(supplement)
    names = by_name(base)
    urls = defaultdict(list)
    for site in base:
        if not site.get("disabled"):
            urls[site["url"]].append(site)
    merged = list(base)
    overlaps = Counter(name_only=0, url_only=0, both=0)
    shadows, decisions = [], []
    inherited = set()
    conflicts = Counter(same_template=0, different_template=0)
    for site in supplement:
        match = names.get(site["name"].lower())
        matches = [] if site.get("disabled") else urls.get(site["url"], [])
        if match is None and not matches:
            merged.append(site)
            continue
        reason = ("both" if matches else "name_only") if match else "url_only"
        overlaps[reason] += 1
        if match and match.get("disabled") and not site.get("disabled"):
            shadows.append((site["name"], match["name"], match.get("disabled_reason", "")))
        # A name and URL can select different rows. Check both independently.
        winners = by_name([match] if match else [])
        winners.update(by_name(matches))
        if trace is not None:
            trace["overlaps"][site["name"]] = (reason, sorted(w["name"] for w in winners.values()))
        for winner in winners.values():
            same = winner["url"] == site["url"]
            decisions.append((site["name"], winner["name"], site["url"], winner["url"], reason, same,
                              restricted(site), restricted(winner)))
            if restricted(site):
                inherited.add(winner["name"])
            if restricted(site) and not winner.get("disabled") and not restricted(winner):
                conflicts["same_template" if same else "different_template"] += 1

    by_name(merged)
    enabled = [site for site in merged if not site.get("disabled")]
    active_names = by_name(enabled)
    listed = [s for s in enabled if not restricted(s)]
    base_listed = [s for s in base if not s.get("disabled") and not restricted(s)]
    references = []
    for site in merged:
        reason = site.get("disabled_reason", "").strip()
        if not site.get("disabled"):
            continue
        prefix = "duplicate of"
        if not reason.lower().startswith(prefix):
            continue
        suffix = reason[len(prefix):]
        if suffix and not suffix[0].isspace():
            continue
        target = active_names.get(suffix.strip().lower())
        if target is None:
            raise ValueError("duplicate annotation has no enabled canonical target")
        if (restricted(site) or site["name"] in inherited) and not restricted(target):
            raise ValueError("canonical target loses a duplicate's restriction")
        references.append((site["name"], target["name"]))
        if trace is not None:
            trace["canonical"][site["name"]] = target["name"]
    return {
        "raw": coverage(base + supplement),
        "overlaps": dict(overlaps),
        "enabled_lost_to_disabled_name": len(shadows),
        "restricted_lost_to_visible_base": dict(conflicts),
        "merged": len(merged),
        "disabled": len(merged) - len(enabled),
        "duplicate_references": len(references),
        "enabled": coverage(enabled),
        "listed": coverage(listed),
        "review": {
            "default": membership(listed, listed_names, "default"),
            "enabled": membership(enabled, enabled_names, "opt-in"),
            "base_default": membership(base_listed, base_names, "base"),
            "disabled_sha256": fingerprint((s["name"], s.get("disabled_reason", ""))
                                           for s in merged if s.get("disabled")),
            "overlaps_sha256": fingerprint(decisions),
            "disabled_winners_sha256": fingerprint(shadows),
            "duplicate_targets_sha256": fingerprint(references),
        },
    }


def check(report, reviewed):
    if any(report["restricted_lost_to_visible_base"].values()):
        raise ValueError("restricted supplement lost to visible base")
    if report["raw"]["entries"] != report["merged"] + sum(report["overlaps"].values()):
        raise ValueError("unaccounted registry rows")
    if reviewed != report["review"]:
        raise ValueError("catalog membership or merge decisions changed; review merge_review.json")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)


def listing(path):
    return path.read_text(encoding="utf-8").splitlines() if path else None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--listing", type=Path, help="captured adler --list-sites output")
    parser.add_argument("--enabled-listing", type=Path, help="listing with --nsfw")
    parser.add_argument("--base-listing", type=Path, help="listing with --no-wmn")
    parser.add_argument("--table", action="store_true", help="print the coverage table as Markdown")
    parser.add_argument("--check", action="store_true", help="require reviewed decisions and listings")
    args = parser.parse_args()
    try:
        if args.check and not all((args.listing, args.enabled_listing, args.base_listing)):
            parser.error("--check requires all three listings")
        inputs = [read_json(args.data_dir / name)["sites"] for name in FILES]
        report = audit(*inputs, listed_names=listing(args.listing),
                       enabled_names=listing(args.enabled_listing), base_names=listing(args.base_listing))
        if args.check:
            check(report, read_json(REVIEW))
        print(coverage_table(report) if args.table else json.dumps(report, indent=2, sort_keys=True))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))
