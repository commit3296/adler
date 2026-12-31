"""Generate a closed-intake integration preview from versioned aggregate receipts."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

DOCS = Path(__file__).resolve().parents[2] / "docs"
EVIDENCE = DOCS / "evidence"
PREVIEW = EVIDENCE / "v0.24.0/v0.24.0-preview.json"
PAGE = DOCS / "v0.24.0-quality-preview.md"
PINS = {
    "v0.24.0/stage01/reference.json": "7d085eedf32981ecace4f21ae14c802c382995754b9004ed29711b9f78d4a70c",
    "v0.24.0/stage02/regression.json": "da64662b46b0ee67d07e21c46f91a175ff042e59b861949e1d76393cb9eb3236",
    "v0.24.0/stage07/control-023.json": "05a0197b10e3ea3b4caafd707e7a626ef9f3a68587c4ab0fe82a830647e3490d",
    "v0.24.0/stage07/routes.json": "9212204ed9ddc1989bf32f5215a3d599ca33d948b7ab59b50d99ecd82a68b122",
    "v0.23.0/stage09/panel.json": "d76df421d81c6159fcde7c0a4cb8cd24bec8ee3a3f1a6651e34fd72e36596be5",
}


def load(name):
    data = (EVIDENCE / name).read_bytes()
    if sha256(data).hexdigest() != PINS[name]:
        raise ValueError(f"unreviewed evidence {name}")
    return json.loads(data)


def build():
    inventory = load("v0.24.0/stage01/reference.json")["inventory"]
    replay = load("v0.24.0/stage02/regression.json")
    prior = load("v0.24.0/stage07/control-023.json")
    routes = load("v0.24.0/stage07/routes.json")
    panel = load("v0.23.0/stage09/panel.json")
    if (panel["claims_allowed"] or panel["reason"] != "intake_not_opened"
            or replay["independent_support"] or any(x is not None for x in panel["metrics"].values())):
        raise ValueError("only closed intake is supported")
    counts = {key: {field: group[field]["count"] for field in ("total", "shipped", "review", "topic")}
              for key, group in inventory["cohorts"].items()}
    # integration24 checks byte identity against tagged inputs, including taxonomy.
    return dict(schema_version=4, tag="v0.24.0", status="preview", reviewed_at="2026-12-31",
                fallback=dict(tag="v0.23.0", schema_version=3, sha256=inventory["quality_schema3_sha256"]),
                sources=PINS.copy(), inventories=counts, topics_added=0, topics_removed=0,
                last_validation=None, undated=counts["raw"]["total"],
                routes=routes["routes"], commands=routes["commands"], unaided_seconds=None,
                regression={k: {field: replay[k][field] for field in ("cases", "changed", "candidate_matches")}
                            for k in ("decoded", "saved")},
                intake="closed", claims_allowed=False, observations=0, accuracy=panel["metrics"],
                candidate_latency=None, archived_v023_control=prior["comparisons"])


def markdown(r):
    lines = [
        "# Adler v0.24.0 quality preview", "",
        f"Offline review on {r['reviewed_at']}. The [preview JSON](evidence/v0.24.0/v0.24.0-preview.json) "
        "uses schema 4. Keep the v0.23.0 release download for schema 3 readers.", "",
        "## What was measured", "",
        f"All {r['routes']} integration routes agreed on the base preview across {r['commands']} commands. "
        "Time to a first result without assistance remains unmeasured.", "",
        "| Fictional inputs | Cases | Matched expected | Changed from v0.23.0 |", "| --- | ---: | ---: | ---: |",
    ]
    for key, label in (("decoded", "Decoded responses"), ("saved", "Saved projections")):
        row = r["regression"][key]
        lines.append(f"| {label} | {row['cases']} | {row['candidate_matches']} | {row['changed']} |")
    lines += ["", "Saved projections bypass signal evaluation. Intake is closed with zero independent observations. "
              "Precision, recall, false positive rate, decision coverage and representation are unavailable.", "",
              "## Reconstructed catalog counts", "",
              "A gap means missing origin or missing non-source tag, counted once per ID. "
              "The review view credits pending origin decisions. Missing topics are counted separately.", "",
              "| Scope | Entries | Shipped gaps | Review gaps | No topic |", "| --- | ---: | ---: | ---: | ---: |"]
    for key, label in (("raw", "All inputs"), ("default", "Combined"), ("base", "Base"), ("ceiling", "Combined ceiling")):
        row = r["inventories"][key]
        lines.append(f"| {label} | {row['total']} | {row['shipped']} | {row['review']} | {row['topic']} |")
    lines += ["", f"Topic additions {r['topics_added']}, removals {r['topics_removed']}. "
              f"All {r['undated']} inputs lack a dated validation. No validation date is available.", "",
              "## Archived latency control", "",
              "These are v0.23.0 measurements against v0.22.0. Each cell shows p95 in milliseconds "
              "for one round of 41 samples. The download includes all medians, p95 values and maxima. "
              "The v0.24.0 campaign is pending. Previous exceptions have expired.", "",
              "| Operation | Round 1 | Round 2 | Round 3 |", "| --- | ---: | ---: | ---: |"]
    controls = r["archived_v023_control"]
    for op in sorted({row["operation"] for row in controls}):
        by_round = {row["round"]: row["times_ms"]["candidate"]["p95"] for row in controls if row["operation"] == op}
        lines.append("| " + op.replace("_", " ") + " | " + " | ".join(str(by_round[i]) for i in (1, 2, 3)) + " |")
    return "\n".join(lines) + "\n"


def outputs(report):
    # Reject a withdrawn, suppressed or modified projection before either format is emitted.
    def encode(value):
        return json.dumps(value, sort_keys=True, allow_nan=False, indent=2) + "\n"

    if encode(report) != encode(build()):
        raise ValueError("only the pinned closed-intake preview may be rendered")
    return {PREVIEW: encode(report), PAGE: markdown(report)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    generated = outputs(build())
    for path, text in generated.items():
        if args.write:
            path.write_bytes(text.encode())
        elif path.read_bytes() != text.encode():
            raise ValueError(f"stale preview {path.name}")
    pins = {path.name: sha256(path.read_bytes()).hexdigest()
            for path in (DOCS / "integrate.md", PAGE, PREVIEW)}
    manifest = PREVIEW.parent / "stage07/pins.json"
    if args.write:
        manifest.write_text(json.dumps(pins, indent=2) + "\n")
    elif pins != json.loads(manifest.read_bytes()):
        raise ValueError("guide or preview changed, resync the companion site")
