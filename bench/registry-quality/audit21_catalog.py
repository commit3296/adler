"""Reproduce the v0.20.0 catalog census from reviewed files. No network or site output."""
import argparse
from collections import Counter, defaultdict
from datetime import date
import json
from pathlib import Path
import subprocess
import tempfile

from metadata import DATA, FILES, labels
from provenance import LEDGERS, read_json, run

AS_OF = date(2026, 12, 28)


def family(signals):
    """Partition by declared signal kinds. Do not infer effectiveness or runtime votes."""
    kinds = {item["kind"] for item in signals}
    if not kinds or kinds - {"status_found", "status_not_found", "body_present", "body_absent",
                             "body_username", "json_username", "redirect_absent"}:
        raise ValueError("Review missing or new signal kinds before comparing families")
    if {"body_username", "json_username"} & kinds:
        return "username"
    if "redirect_absent" in kinds:
        return "redirect"
    body = kinds & {"body_present", "body_absent"}
    return ("status_only", "one_body_kind", "both_body_kinds")[len(body)]


def split_groups(pairs):
    """Keep transitive links between shared templates and rule arrays in one split."""
    neighbors = defaultdict(set)
    weights = Counter()
    for (template, signature), count in pairs.items():
        left, right = ("template", template), ("array", signature)
        neighbors[left].add(right)
        neighbors[right].add(left)
        weights[left] += count
    sizes = []
    while neighbors:
        todo = {next(iter(neighbors))}
        size = 0
        while todo:
            key = todo.pop()
            if key in neighbors:
                size += weights[key]
                todo.update(neighbors.pop(key))
        sizes.append(size)
    return {"split_groups": len(sizes), "largest_split_group": max(sizes, default=0),
            "singleton_groups": sizes.count(1)}


def census(rows):
    stats = Counter(rows=len(rows))
    templates, arrays, pairs, engines, examples, revisions = (Counter() for _ in range(6))
    for site, entry, engine in rows:
        signals = site.get("signals") or engine["signals"]
        signature = json.dumps(signals, sort_keys=True, separators=(",", ":"))
        templates[site["url"]] += 1
        arrays[signature] += 1
        pairs[(site["url"], signature)] += 1
        revisions[entry["rule_revision"]] += 1
        if not site.get("signals"):
            engines[site["engine"]] += 1
        value = site.get("known_present", [])
        items = [value] if isinstance(value, str) else value
        distinct = labels(items)
        if distinct:
            examples[tuple(sorted(distinct))] += 1
        tags = site.get("tags", [])
        stats.update({
            "http_template": site["url"].startswith("http://"),
            "no_upstream": entry["upstream"] is None,
            "missing_tags": not labels(tags),
            "repeated_tags": len(labels(tags)) < len([t for t in tags if t.strip()]),
            "missing_examples": not distinct,
            "known_absent_declared": bool(site.get("known_absent")),
            "single_example": len(distinct) == 1,
            "blue_only": distinct == {"blue"},
            "multiple_examples": len(distinct) > 1,
            "repeated_examples": len(distinct) < len([i for i in items if i.strip()]),
            "gate_declared": bool(site.get("regex_check", engine.get("regex_check"))),
            "inherits_signals": not site.get("signals"),
            "maintenance_claim": "maintenance" in entry,
            "unknown_validation": "validation" not in entry,
        })
    for name, counts in (("templates", templates), ("arrays", arrays), ("template_array", pairs),
                         ("revisions", revisions), ("engines", engines), ("example_sets", examples)):
        stats["distinct_" + name] = len(counts)
        stats["largest_" + name] = max(counts.values(), default=0)
    stats.update(split_groups(pairs))
    return stats


def audit():
    # Verify membership fingerprints, legacy IDs and exact ledger bytes before joining.
    review = run(None, AS_OF)
    inputs = {f: read_json(DATA / f) for f in FILES}
    rows = []
    for filename, data in inputs.items():
        ledger = read_json(DATA / LEDGERS[filename])
        engines = {**data.get("engines", {}), **inputs[FILES[0]].get("engines", {})}
        for site, entry in zip(data["sites"], ledger["rows"], strict=True):
            if site["name"] != entry["name"]:
                raise ValueError("ledger order changed")
            engine = engines[site["engine"]] if "engine" in site else {}
            rows.append((site, entry, engine))
    enabled = [r for r in rows if r[1]["disposition"] in {"default", "restricted"}]
    listed = [r for r in enabled if r[1]["disposition"] == "default"]
    groups = defaultdict(list)
    for row in listed:
        site, _, engine = row
        groups[family(site.get("signals") or engine["signals"])].append(row)
    result = {"raw": census(rows), "enabled": census(enabled), "default": census(listed)}
    if any(stats["rows"] != review[key] for key, stats in result.items()):
        raise ValueError("cohort mismatch")
    return {"review": review, "cohorts": result,
            "default_families": {key: census(group) for key, group in groups.items()}}


def rust_report(*args):
    """Link the small checker against Cargo's locked artifacts on this host."""
    build = subprocess.check_output(
        ["cargo", "build", "--offline", "--locked", "-p", "adler-core", "--message-format=json"],
        cwd=DATA.parents[1], text=True,
    )
    libraries = {}
    for line in build.splitlines():
        artifact = json.loads(line)
        name = artifact.get("target", {}).get("name")
        if name in {"regex", "adler_core"} and artifact["reason"] == "compiler-artifact":
            libraries[name] = next(Path(f) for f in artifact["filenames"] if f.endswith(".rlib"))
    with tempfile.TemporaryDirectory() as temp:
        binary = Path(temp) / "audit21_gates"
        subprocess.run([
            "rustc", "--edition=2024", str(Path(__file__).with_name("audit21_gates.rs")),
            "-L", f"dependency={libraries['regex'].parent}",
            "--extern", f"regex={libraries['regex']}",
            "--extern", f"adler_core={libraries['adler_core']}", "-o", str(binary),
        ], check=True)
        return subprocess.check_output([binary, *args], text=True)


def rust_gates(cohorts):
    output = rust_report()
    result = {}
    keys = ("rows", "gate_declared", "compile_failed", "distinct_invalid_patterns",
            "compiled_with_examples", "rejects_all_declared_examples")
    for line in output.splitlines():
        name, *values = line.split()
        result[name] = dict(zip(keys, map(int, values), strict=True))
        if any(result[name][key] != cohorts[name][key] for key in ("rows", "gate_declared")):
            raise ValueError("Rust and Python census disagree")
    if set(result) != {"default", "enabled"}:
        raise ValueError("incomplete Rust census")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rust-gates", action="store_true", help="check gates with locked Rust regex")
    report = audit()
    if parser.parse_args().rust_gates:
        report["gates"] = rust_gates(report["cohorts"])
    print(json.dumps(report, indent=2, sort_keys=True))
