"""Offline aggregate audit of the bundled v0.18 merge policy.

Run schema validation first. Use the Rust loader accounting test as the
authority if either its merge or default filter changes.
"""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from compare import unique_keys
from metadata import DATA, FILES, summarize


def restricted(site):
    return any(tag.lower() == "nsfw" for tag in site.get("tags", []))


def by_name(rows):
    index = {site["name"].lower(): site for site in rows}
    if len(index) != len(rows):
        raise ValueError("ambiguous case-insensitive registry names")
    return index


def coverage(rows):
    if not rows:
        return {"entries": 0}
    counts = summarize({"sites": rows})
    keys = ("entries", "tags_missing", "source_tag_missing", "known_present_missing",
            "known_present_blue_only", "freshness_unknown")
    tags = [site.get("tags", []) for site in rows]
    ranks = Counter(site["popularity"] for site in rows if "popularity" in site)
    return {
        **{k: counts[k] for k in keys},
        "source_tags_only": sum(bool(labels) and all(t.startswith("source:") for t in labels)
                                for labels in tags),
        "ranked": sum(ranks.values()),
        "distinct_ranks": len(ranks),
    }


def audit(base, supplement, listed_names=None):
    """Measure input metadata without exporting names, URLs or example values."""
    by_name(supplement)
    names = by_name(base)
    # The loader reserves disabled names but only claims enabled URLs.
    urls = defaultdict(list)
    for site in base:
        if not site.get("disabled"):
            urls[site["url"]].append(site)
    merged = list(base)
    overlaps = Counter(name_only=0, url_only=0, both=0)
    disabled_winners = 0
    conflicts = Counter(same_template=0, different_template=0)
    for site in supplement:
        match = names.get(site["name"].lower())
        matches = [] if site.get("disabled") else urls.get(site["url"], [])
        if match is None and not matches:
            merged.append(site)
            continue
        if match is not None:
            overlaps["both" if matches else "name_only"] += 1
            disabled_winners += bool(match.get("disabled")) and not site.get("disabled")
            winners = [match]
        else:
            overlaps["url_only"] += 1
            winners = matches
        if not site.get("disabled") and restricted(site):
            visible = [w for w in winners if not w.get("disabled") and not restricted(w)]
            if visible:
                same = any(w["url"] == site["url"] for w in visible)
                conflicts["same_template" if same else "different_template"] += 1

    enabled = [site for site in merged if not site.get("disabled")]
    active_names = by_name(enabled)
    listed = [site for site in enabled if not restricted(site)]
    if listed_names is not None and sorted(listed_names) != sorted(s["name"] for s in listed):
        raise ValueError("default listing differs from the loader output")
    references = [
        site["disabled_reason"].removeprefix("duplicate of ").strip().lower()
        for site in merged if site.get("disabled") and
        site.get("disabled_reason", "").startswith("duplicate of ")
    ]
    return {
        "raw": coverage(base + supplement),
        "overlaps": dict(overlaps),
        "enabled_lost_to_disabled_name": disabled_winners,
        "restricted_lost_to_visible_base": dict(conflicts),
        "merged": len(merged),
        "disabled": len(merged) - len(enabled),
        "duplicate_references": len(references),
        "unresolved_duplicate_references": sum(key not in active_names for key in references),
        "enabled": coverage(enabled),
        "listed": coverage(listed),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--listing", type=Path, help="compare with captured adler --list-sites output")
    args = parser.parse_args()
    try:
        inputs = [json.loads((args.data_dir / name).read_text(encoding="utf-8"),
                             object_pairs_hook=unique_keys)["sites"] for name in FILES]
        names = args.listing.read_text(encoding="utf-8").splitlines() if args.listing else None
        print(json.dumps(audit(*inputs, listed_names=names), indent=2, sort_keys=True))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))
