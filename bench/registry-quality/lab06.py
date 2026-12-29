"""Stage 06. Compare local signal controls and saved projections separately."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import cohort06
import metrics06
import probe06
import projection07
from compare import ROOT, unique_keys
from snapshot import RELEASES, digest, tagged_source

HERE = Path(__file__).resolve().parent
TAG = "v0.20.0"
BASELINE = HERE / "history" / "stage06-v0.20.0.json"
ADAPTER = Path("adler-core/src/synthetic_controls.rs")
SECTIONS = ("response_controls", "saved_projections")
FIELDS = ("status", "final_url", "body", "username", "signals")


def datasets():
    saved = cohort06.load_cases()
    controls = []
    for card in cohort06.controls():
        payload = {key: card[key] for key in FIELDS}
        controls.append(dict(card, condition="clean", variant=None, parent=None,
                             disputed=False, exclusion=None, fixture=payload,
                             fixture_sha256=cohort06.sha256(payload)))
    return dict(zip(SECTIONS, (controls, saved), strict=True))


def parse_controls(output, cases):
    lines = [line.removeprefix("CONTROL_JSON=") for line in output.splitlines()
             if line.startswith("CONTROL_JSON=")]
    if len(lines) != 1:
        raise ValueError("missing or repeated signal output")
    observed = json.loads(lines[0])
    if (not isinstance(observed, list) or len(observed) != len(cases)
            or any(v not in probe06.KINDS for v in observed)):
        raise ValueError("invalid or incomplete signal output")
    return [dict(id=c["id"], fixture_sha256=c["fixture_sha256"], outcome=v,
                 reason="no_vote" if v == "uncertain" else None, stage=None)
            for c, v in zip(cases, observed, strict=True)]


def measure(source, groups, observe=probe06.observe):
    # Build the CLI and the private test adapter from the same tree.
    target = source / "target"
    env = dict(os.environ, CARGO_TARGET_DIR=str(target))
    subprocess.run(["cargo", "build", "--locked", "--offline", "-p", "adler-cli"],
                   cwd=source, env=env, check=True, stdout=sys.stderr)
    binary = target / "debug" / ("adler.exe" if os.name == "nt" else "adler")
    controls, saved = (groups[k] for k in SECTIONS)
    with tempfile.TemporaryDirectory() as tmp:
        payload = Path(tmp) / "responses.json"
        payload.write_text(json.dumps([c["fixture"] for c in controls]), encoding="utf8")
        output = subprocess.check_output([
            "cargo", "test", "--offline", "--locked", "-p", "adler-core", "--lib", "--",
            "--ignored", "--exact", "synthetic_controls::classify_controls", "--nocapture",
            "--format=terse"], env=dict(env, ADLER_LAB_CONTROLS=str(payload)), cwd=source, text=True)
    return {"response_controls": parse_controls(output, controls),
            "saved_projections": observe(binary, saved)}


def historical(groups):
    # Install only the test adapter. The CLI never invokes the embedded Web UI.
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)
        tagged_source(TAG, source, replay=True)
        web = Path("adler-server/web/dist")
        shutil.copytree(ROOT / web, source / web)
        shutil.copyfile(ROOT / ADAPTER, source / ADAPTER)
        with (source / ADAPTER.with_name("lib.rs")).open("a", encoding="utf8") as lib:
            lib.write("\n#[cfg(test)]\nmod synthetic_controls;\n")
        return measure(source, groups)


def binding():
    return dict(tag=TAG, commit=RELEASES[TAG][0], cohort_sha256=digest(cohort06.MANIFEST),
                adapter_sha256=digest(ROOT / ADAPTER), observer_sha256=digest(HERE / "probe06.py"))


def read_baseline():
    if digest(BASELINE) != "f67f5071f1a581e4de7a63023325fc3bf08327b97096c7dce10457fa2a681521":
        raise ValueError("historical observations changed")
    commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", f"refs/tags/{TAG}^{{commit}}"], cwd=ROOT, text=True)
    if commit.strip() != RELEASES[TAG][0]:
        raise ValueError("untrusted baseline tag")
    return json.loads(BASELINE.read_text(), object_pairs_hook=unique_keys)


def validate_baseline(data, groups):
    if data["binding"] != binding():
        raise ValueError("baseline source or fixture binding changed")
    for key in SECTIONS:
        rows = data[key]
        ids = {c["id"]: c["fixture_sha256"] for c in groups[key] if c["exclusion"] is None}
        if (len(rows) != len(ids) or {r["id"]: r["fixture_sha256"] for r in rows} != ids
                or any(r["outcome"] not in probe06.KINDS for r in rows)):
            raise ValueError("incomplete historical measurement")


# Reviewed against the complete, frozen manifest. Each exception is restricted
# to its own condition and exact reason pair. A missing fix also fails review.
REVIEWED = {"conflict": "mixed_rows", "missing": "missing_reason", "invalid": "other"}


def review(section, row):
    previous = REVIEWED.get(row["condition"]) if section == "saved_projections" else None
    if not previous:
        return "unreviewed" if row["changed"] else "unchanged"
    old, new = row["baseline"], row["candidate"]
    if (old["outcome"] == new["outcome"] == "uncertain" and old["reason"] == previous
            and new["reason"] == "invalid_saved_outcome"):
        return "reviewed"
    return "unreviewed"


def paired(groups, baseline, candidate):
    report = {"suite": "local-observations-v1", "binding": binding(),
              "split_intersections": cohort06.intersections(cohort06.read_manifest()["sources"]),
              "generalization": "unknown"}
    failures = []
    for key in SECTIONS:
        section = metrics06.compare(groups[key], baseline[key], candidate[key])
        for row in section["transitions"]:
            row["review"] = review(key, row)
            if row["review"] == "unreviewed":
                section["violations"].append(f"{key}/{row['id']} needs decision review")
        section["reviewed_ids"] = [r["id"] for r in section["transitions"] if r["review"] == "reviewed"]
        report[key] = section
        failures.extend(section["violations"])
        if any(s["unevaluated_families"] for s in section["splits"].values()):
            failures.append(f"{key} incomplete family support")
    report["violations"] = failures
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", action="store_true", help="reproduce pinned tag observations")
    args = parser.parse_args()
    groups = datasets()
    baseline = read_baseline()
    validate_baseline(baseline, groups)
    if args.replay:
        if dict(binding=binding(), **historical(groups)) != baseline:
            raise ValueError("historical replay differs from frozen observations")
        return 0
    report = paired(groups, baseline, measure(ROOT, groups, projection07.observe))
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    return int(bool(report["violations"]))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyError, ValueError, TypeError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"Stage 06 execution failed: {error}")
