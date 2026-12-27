"""Compare two offline quality reports. Metadata changes are informational.

Exit codes: 0 unchanged or improved, 1 regression, 2 invalid input,
3 different fixture suite or class sizes. Counts include abstentions.
"""

import argparse
import json
import math
from pathlib import Path
import re


COUNTS = ("tp", "tn", "fp", "fn", "uncertain_positive", "uncertain_negative")
GUARDED = ("fp", "fn", "uncertain_positive", "uncertain_negative")
EXIT = {"ok": 0, "regression": 1, "invalid": 2, "incomparable": 3}


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"non-finite number {text}")
    return value


def class_sizes(counts):
    return {
        "positive": counts["tp"] + counts["fn"] + counts["uncertain_positive"],
        "negative": counts["tn"] + counts["fp"] + counts["uncertain_negative"],
    }


def load(path):
    with path.open(encoding="utf-8") as stream:
        data = json.load(stream, object_pairs_hook=unique_keys,
                         parse_constant=finite_float, parse_float=finite_float)
    if not isinstance(data, dict):
        raise ValueError("expected a report object")
    if not isinstance(data.get("version"), str) or not data["version"].strip():
        raise ValueError("missing version")
    digest = data.get("suite_sha256")
    if not isinstance(digest, str) or not re.fullmatch("[a-fA-F0-9]{64}", digest):
        raise ValueError("expected a hexadecimal suite_sha256 digest")
    if not isinstance(data.get("metadata"), dict):
        raise ValueError("expected a metadata object")
    counts = data.get("synthetic")
    if not isinstance(counts, dict):
        raise ValueError("expected a synthetic object")
    for key in COUNTS:
        if type(counts.get(key)) is not int or counts[key] < 0:
            raise ValueError(f"synthetic.{key} must be a nonnegative integer")
    if not all(class_sizes(counts).values()):
        raise ValueError("both synthetic classes must be represented")
    return data


def numeric_fields(value, path=""):
    """Use JSON Pointer paths so literal slashes and nested keys stay distinct."""
    if isinstance(value, dict):
        for key, child in value.items():
            segment = key.replace("~", "~0").replace("/", "~1")
            yield from numeric_fields(child, f"{path}/{segment}")
    elif type(value) in (int, float):
        yield path, value


def changes(before, after):
    result = {}
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        if old != new:
            result[key] = {"before": old, "after": new,
                           "delta": new - old if key in before and key in after else None}
    return result


def compare(baseline, current):
    before, after = baseline["synthetic"], current["synthetic"]
    output = {
        "baseline": baseline["version"],
        "current": current["version"],
        "metadata_changes": changes(dict(numeric_fields(baseline["metadata"])),
                                    dict(numeric_fields(current["metadata"]))),
    }
    reasons = []
    if baseline["suite_sha256"].lower() != current["suite_sha256"].lower():
        reasons.append("suite_sha256 changed")
    sizes = class_sizes(before)
    for label, count in class_sizes(after).items():
        if sizes[label] != count:
            reasons.append(f"{label} class size changed from {sizes[label]} to {count}")
    if reasons:
        return dict(output, status="incomparable", reasons=reasons)

    regressions = [key for key in GUARDED if after[key] > before[key]]
    return dict(output, status="regression" if regressions else "ok",
                class_sizes=sizes, regressions=regressions,
                synthetic_changes=changes({k: before[k] for k in COUNTS},
                                          {k: after[k] for k in COUNTS}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("current", type=Path)
    args = parser.parse_args()
    try:
        output = compare(load(args.baseline), load(args.current))
        print(json.dumps(output, indent=2, allow_nan=False))
        return EXIT[output["status"]]
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}))
        return EXIT["invalid"]


if __name__ == "__main__":
    raise SystemExit(main())
