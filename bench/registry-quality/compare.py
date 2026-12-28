"""Compare offline quality reports. Input changes require explicit review.

Exit codes: 0 unchanged, 1 regression or review required, 2 invalid input,
3 different measurement code or class sizes. Counts include abstentions.
"""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import tomllib

from metadata import FIELDS, FILES, summarize


COUNTS = ("tp", "tn", "fp", "fn", "uncertain_positive", "uncertain_negative")
GUARDED = ("fp", "fn", "uncertain_positive", "uncertain_negative")
ROOT = Path(__file__).resolve().parents[2]
EXIT = {"ok": 0, "regression": 1, "review_required": 1, "invalid": 2, "incomparable": 3}
LEGACY_SUITE = "fd3e0aa8dfbb0298c3a1634c234769af6fb67ddef09f8e61220567a75fd27393"
EXPECTED = {
    f"{label}-{index:02}": verdict
    for label, verdict in (("present", "found"), ("absent", "not_found"))
    for index in range(1, 7)
}
BUCKET = {
    "found": {"found": "tp", "not_found": "fn", "uncertain": "uncertain_positive"},
    "not_found": {"found": "fp", "not_found": "tn", "uncertain": "uncertain_negative"},
}


def validate_cases(cases, counts):
    """Reconstruct the votes-v1 confusion matrix from independently labelled IDs."""
    if not isinstance(cases, list):
        raise ValueError("expected synthetic cases")
    seen = set()
    actual = dict.fromkeys(COUNTS, 0)
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("id"), str):
            raise ValueError("missing case ID")
        key = case["id"]
        if key in seen or key not in EXPECTED:
            raise ValueError(f"duplicate or unknown case ID {key!r}")
        seen.add(key)
        if case.get("expected") != EXPECTED[key]:
            raise ValueError(f"invalid expected verdict for {key}")
        observed = case.get("observed")
        buckets = BUCKET[EXPECTED[key]]
        if not isinstance(observed, str) or observed not in buckets:
            raise ValueError(f"invalid observed verdict for {key}")
        actual[buckets[observed]] += 1
    missing = sorted(EXPECTED.keys() - seen)
    if missing:
        raise ValueError(f"missing case IDs {missing}")
    if actual != counts:
        raise ValueError("synthetic counts disagree with case outcomes")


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


def git_bytes(*args):
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as exc:
        raise ValueError("missing trusted release tag or input blob, fetch tags first") from exc


def validate_provenance(data):
    version = data["version"]
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:(?:-rc\.[1-9][0-9]*)? \(working tree\))?", version):
        raise ValueError("expected a release tag or working tree version")
    inputs = data.get("input_sha256")
    if not isinstance(inputs, dict) or set(inputs) != set(FILES):
        raise ValueError("expected input_sha256 for both registry files")
    if version.endswith(" (working tree)"):
        manifest = tomllib.loads((ROOT / "Cargo.toml").read_text(encoding="utf-8"))
        package = manifest["workspace"]["package"]
        if version != f"v{package['version']} (working tree)":
            raise ValueError("working tree version disagrees with Cargo.toml")
        commit = None
    else:
        commit = git_bytes("rev-parse", "--verify", f"refs/tags/{version}^{{commit}}").decode().strip()
    if "release_commit" not in data or data["release_commit"] != commit:
        raise ValueError(f"release_commit does not match {version}")
    for name in FILES:
        path = f"adler-core/data/{name}"
        source = git_bytes("cat-file", "blob", f"{commit}:{path}") if commit else (ROOT / path).read_bytes()
        if inputs[name] != hashlib.sha256(source).hexdigest():
            raise ValueError(f"input_sha256 disagrees with {version} for {name}")
        # Recompute from exactly the bytes we hashed. Consistent file and
        # total counters alone cannot detect a paired edit to the report.
        raw = json.loads(source, object_pairs_hook=unique_keys,
                         parse_constant=finite_float, parse_float=finite_float)
        if dict(summarize(raw)) != data["metadata"]["files"][name]:
            raise ValueError(f"metadata disagrees with {version} source for {name}")


def validate_metadata(data):
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("expected metadata schema version 1")
    files = data.get("files")
    if not isinstance(files, dict) or set(files) != set(FILES):
        raise ValueError("expected both registry files")
    totals = data.get("totals")
    for name, counts in [*files.items(), ("totals", totals)]:
        if not isinstance(counts, dict):
            raise ValueError(f"missing metadata counts for {name}")
        if counts.keys() - set(FIELDS):
            raise ValueError(f"unknown metadata categories for {name}")
        for key in FIELDS:
            if type(counts.get(key)) is not int or counts[key] < 0:
                raise ValueError(f"invalid metadata count for {name}/{key}")
        if not counts["entries"] or any(counts[k] > counts["entries"] for k in FIELDS):
            raise ValueError(f"inconsistent entry count for {name}")
        for prefix, denominator in (("source_", "entries"), ("known_present_", "entries"),
                                    ("disabled_", "disabled")):
            if sum(counts[key] for key in FIELDS if key.startswith(prefix)) != counts[denominator]:
                raise ValueError(f"inconsistent {prefix} categories for {name}")
        if counts["enabled_with_reason"] + counts["disabled"] > counts["entries"]:
            raise ValueError(f"inconsistent enabled_with_reason for {name}")
    for key in FIELDS:
        if totals[key] != sum(counts[key] for counts in files.values()):
            raise ValueError(f"metadata total disagrees with files for {key}")


def load(path):
    with path.open(encoding="utf-8") as stream:
        data = json.load(stream, object_pairs_hook=unique_keys,
                         parse_constant=finite_float, parse_float=finite_float)
    if not isinstance(data, dict):
        raise ValueError("expected a report object")
    if not isinstance(data.get("version"), str) or not data["version"].strip():
        raise ValueError("missing version")
    for field in ("suite_sha256", "metadata_script_sha256"):
        digest = data.get(field)
        if not isinstance(digest, str) or not re.fullmatch("[a-fA-F0-9]{64}", digest):
            raise ValueError(f"expected a hexadecimal {field} digest")
    validate_metadata(data.get("metadata"))
    counts = data.get("synthetic")
    if not isinstance(counts, dict) or set(counts) != set(COUNTS):
        raise ValueError("expected the six votes-v1 counters only")
    for key in COUNTS:
        if type(counts.get(key)) is not int or counts[key] < 0:
            raise ValueError(f"synthetic.{key} must be a nonnegative integer")
    if not all(class_sizes(counts).values()):
        raise ValueError("both synthetic classes must be represented")
    legacy = (data["version"] in {"v0.16.0", "v0.17.0"}
              and data["suite_sha256"].lower() == LEGACY_SUITE)
    if legacy:
        if "cases" in data:
            raise ValueError("aggregate-only suite cannot attest to case outcomes")
    else:
        validate_cases(data.get("cases"), counts)
    validate_provenance(data)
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


def compare(baseline, current, reviewed_inputs=None):
    before, after = baseline["synthetic"], current["synthetic"]
    output = {
        "baseline": baseline["version"],
        "current": current["version"],
        "changed_inputs": [name for name in FILES
                           if baseline["input_sha256"][name] != current["input_sha256"][name]],
    }
    reasons = []
    if reviewed_inputs is not None and reviewed_inputs != current["input_sha256"]:
        raise ValueError("reviewed input digests disagree with current report")
    if baseline["metadata_script_sha256"].lower() != current["metadata_script_sha256"].lower():
        reasons.append("metadata_script_sha256 changed")
    else:
        output["metadata_changes"] = changes(dict(numeric_fields(baseline["metadata"])),
                                             dict(numeric_fields(current["metadata"])))
    if baseline["suite_sha256"].lower() != current["suite_sha256"].lower():
        reasons.append("suite_sha256 changed")
    if ("cases" in baseline) != ("cases" in current):
        reasons.append("case-level results unavailable for one report")
    sizes = class_sizes(before)
    for label, count in class_sizes(after).items():
        if sizes[label] != count:
            reasons.append(f"{label} class size changed from {sizes[label]} to {count}")
    if reasons:
        return dict(output, status="incomparable", reasons=reasons)

    regressions = [key for key in GUARDED if after[key] > before[key]]
    status = "regression" if regressions else "ok"
    if output["changed_inputs"] and reviewed_inputs is None and not regressions:
        status = "review_required"
    if "cases" in baseline:
        previous = {row["id"]: row["observed"] for row in baseline["cases"]}
        latest = {row["id"]: row["observed"] for row in current["cases"]}
        output["case_changes"] = {
            key: {"before": previous[key], "after": latest[key]}
            for key in sorted(previous) if previous[key] != latest[key]
        }
        if output["case_changes"] and not regressions:
            status = "review_required"
    return dict(output, status=status,
                class_sizes=sizes, regressions=regressions,
                total=sum(sizes.values()),
                unresolved=after["uncertain_positive"] + after["uncertain_negative"],
                synthetic_changes=changes({k: before[k] for k in COUNTS},
                                          {k: after[k] for k in COUNTS}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("current", type=Path)
    parser.add_argument("--reviewed-inputs", type=Path,
                        help="reviewed current registry digests for a deliberate input change")
    args = parser.parse_args()
    try:
        reviewed = (json.loads(args.reviewed_inputs.read_text(encoding="utf-8"),
                               object_pairs_hook=unique_keys) if args.reviewed_inputs else None)
        if args.reviewed_inputs and not isinstance(reviewed, dict):
            raise ValueError("expected an object of reviewed registry digests")
        output = compare(load(args.baseline), load(args.current), reviewed)
        print(json.dumps(output, indent=2, allow_nan=False))
        return EXIT[output["status"]]
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}))
        return EXIT["invalid"]


if __name__ == "__main__":
    raise SystemExit(main())
