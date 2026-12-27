"""Offline completeness audit of the two input files, before merging or filtering.

The registry schema has no per-entry verification date. File timestamps,
example values and source labels cannot establish freshness or correctness.
Only aggregate counts leave this module.
"""

import argparse
from collections import Counter
import json
from pathlib import Path


DATA = Path(__file__).resolve().parents[2] / "adler-core" / "data"
FILES = ("sites.json", "sites_wmn.json")
FIELDS = (
    "entries", "disabled", "disabled_reason_missing", "disabled_duplicate",
    "disabled_honest_limits", "disabled_other", "enabled_with_reason",
    "tags_missing", "source_tag_missing", "source_tag_multiple",
    "source_maigret", "source_wmn", "source_sherlock", "source_other",
    "known_present_missing", "known_present_blue_only", "known_present_blue_with_others",
    "known_present_other", "freshness_unknown",
)


def labels(values):
    """Count nonblank labels only. Repeating a value adds no evidence."""
    if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
        raise ValueError("expected an array of strings")
    return {value.strip() for value in values if value.strip()}


def summarize(data):
    if not isinstance(data, dict) or not isinstance(data.get("sites"), list) or not data["sites"]:
        raise ValueError("expected a nonempty sites array")
    counts = Counter(dict.fromkeys(FIELDS, 0))
    for site in data["sites"]:
        if not isinstance(site, dict) or not isinstance(site.get("disabled", False), bool):
            raise ValueError("expected a site object with an optional boolean disabled flag")
        counts["entries"] += 1
        counts["freshness_unknown"] += 1

        # 'source' denotes a mirror's canonical site, not upstream attribution.
        tags = labels(site.get("tags", []))
        counts["tags_missing"] += not tags
        sources = {tag[7:].strip() for tag in tags if tag.startswith("source:") and tag[7:].strip()}
        if not sources:
            counts["source_tag_missing"] += 1
        elif len(sources) > 1:
            counts["source_tag_multiple"] += 1
        else:
            source = sources.pop()
            key = source if source in {"maigret", "wmn", "sherlock"} else "other"
            counts[f"source_{key}"] += 1

        value = site.get("known_present", [])
        examples = labels([value] if isinstance(value, str) else value)
        if not examples:
            counts["known_present_missing"] += 1
        elif examples == {"blue"}:
            counts["known_present_blue_only"] += 1
        elif "blue" in examples:
            counts["known_present_blue_with_others"] += 1
        else:
            counts["known_present_other"] += 1

        reason = site.get("disabled_reason", "")
        if not isinstance(reason, str):
            raise ValueError("expected a string disabled_reason")
        reason = reason.strip()
        if site.get("disabled"):
            counts["disabled"] += 1
            if not reason:
                counts["disabled_reason_missing"] += 1
            elif reason.startswith("duplicate of "):
                counts["disabled_duplicate"] += 1
            elif reason.startswith("Honest Limits:"):
                counts["disabled_honest_limits"] += 1
            else:
                counts["disabled_other"] += 1
        elif reason:
            counts["enabled_with_reason"] += 1
    return counts


def audit(data_dir=DATA):
    totals = Counter()
    files = {}
    for filename in FILES:
        try:
            data = json.loads((data_dir / filename).read_text(encoding="utf-8"))
            files[filename] = summarize(data)
        except ValueError as exc:
            raise ValueError(f"{filename}: {exc}") from exc
        totals.update(files[filename])
    return {"schema_version": 1, "totals": totals, "files": files}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DATA, help="directory with both registry files")
    args = parser.parse_args()
    try:
        print(json.dumps(audit(args.data_dir), indent=2, sort_keys=True))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
