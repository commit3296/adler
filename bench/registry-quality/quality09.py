"""Build the aggregate v0.21 quality download from frozen local evidence."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import statistics
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench/runtime"))
import budget08
import catalog09
import outcomes09

TAG = "v0.21.0"
EVIDENCE = ROOT / "docs/evidence/v0.21.0"
PREVIEW = EVIDENCE / (TAG + "-preview.json")
SECTIONS = ("registry", "validation", "regressions", "outcomes", "runtime")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def runtime():
    folder = EVIDENCE / "history-optimization"
    files = {name: folder / (name + ".json") for name in ("reads", "saves", "budget", "steady")}
    data = {key: json.loads(file.read_bytes()) for key, file in files.items()}
    reads, saves, budget, steady = (data[k] for k in files)
    require(budget08.compare(reads, saves) == budget, "runtime assessment mismatch")
    require(not reads["isolated"] and not saves["isolated"] and saves["complete"]
            and all(f["phase"] == "connect" and f["timeout"] for r in reads["rounds"]
                    for f in r["failures"]), "review runtime disclosures")
    require(steady["fixture"] == reads["fixture"] == saves["fixture"], "runtime fixture mismatch")
    require(steady["response_sha256"] == reads["response_sha256"]
            and steady["machine"] == reads["machine"]
            and all(steady["binaries"][arm] == reads["binaries"][arm]
                    for arm in ("before", "candidate")), "runtime builds or projections differ")
    require(steady["complete"] and not steady["isolated"]
            and (steady["samples"], steady["warmup"]) == (41, 3)
            and [r["round"] for r in steady["rounds"]] == [1, 2, 3], "unexpected steady run")
    metrics = {}

    def add(key, label, value, unit):
        metrics[key] = dict(label=label, value=value, unit=unit)

    add("rows", "Synthetic results per file", reads["fixture"]["outcomes_per_file"], "results")
    add("complete", "Complete four-build rounds", sum(r["complete"] for r in reads["rounds"]), "rounds")
    add("attempted", "Four-build rounds attempted", len(reads["rounds"]), "rounds")
    add("timeouts", "Fresh connection timeouts", reads["timeouts"], "timeouts")
    add("save_timeouts", "Save and reload timeouts", saves["timeouts"], "timeouts")
    add("missed", "Save or reload comparisons over budget",
        sum(bool(c["missed"]) for c in budget["comparisons"] if c["operation"].startswith(("save_", "reload_"))),
        "comparisons")
    add("save_comparisons", "Save and reload comparisons",
        sum(c["operation"].startswith(("save_", "reload_")) for c in budget["comparisons"]), "comparisons")
    add("steady", "Completed keep-alive rounds", len(steady["rounds"]), "rounds")
    add("samples", "Measured requests per build, route and keep-alive round", steady["samples"], "requests")
    for route, label in (("list", "List"), ("get", "Single record")):
        for arm, suffix in (("before", "before"), ("candidate", "after")):
            medians = []
            for r in steady["rounds"]:
                rows = [s for s in r["samples"] if s["variant"] == arm and s["operation"] == route]
                require(len(r["samples"]) == 164 and [s["run"] for s in rows] == list(range(4, 45)),
                        "incomplete keep-alive series")
                medians.append(budget08.stats(rows, "ns")["median"])
            add(route + "_" + arm, label + " median " + suffix + " optimization",
                round(statistics.median(medians) / 1000), "µs")
    return dict(title="Local history performance", denominator=reads["fixture"]["files"],
                unit="synthetic history files", metrics=metrics,
                notes=[
                    "Apple M5, shared host. The release budget remains open. Fresh connection failures occurred before the HTTP request.",
                    "Keep-alive timings are the median of three round medians in microseconds, after three warmups per round. They measure local history reads only.",
                    "The save and reload budget allows 10% above v0.20.0 at the median and p95. Each comparison covers one operation, round, process mode and file count."
                ], fixture_sha256=reads["fixture"]["fixture_sha256"],
                sources=[p.relative_to(ROOT).as_posix() for p in files.values()])


def count(value):
    return type(value) is int and 0 <= value < 2**53


def seal(section):
    required = {"title", "denominator", "unit", "metrics", "notes", "sources"}
    require(set(section) in (required, required | {"fixture_sha256"}), "unexpected section fields")
    require(count(section["denominator"]) and section["denominator"] > 0, "invalid denominator")
    require(section["metrics"] and section["notes"] and section["sources"], "missing evidence")
    for key, metric in section["metrics"].items():
        require(re.fullmatch("[a-z][a-z0-9_]*", key)
                and set(metric) == {"label", "value", "unit"}
                and (metric["value"] is None or count(metric["value"])), "invalid metric " + key)
    if "fixture_sha256" in section:
        require(re.fullmatch("[a-f0-9]{64}", section["fixture_sha256"]), "invalid fixture hash")
    sources = {}
    for path in sorted(section["sources"]):
        source = (ROOT / path).resolve()
        require(source.is_relative_to(ROOT) and source.relative_to(ROOT).as_posix() == path,
                "source outside repository")
        sources[path] = sha256(source.read_bytes()).hexdigest()
    result = dict(tag=TAG, **{**section, "sources": sources})
    result["receipt"] = sha256(compact(result)).hexdigest()
    return result


def build(revision, status):
    require(re.fullmatch("[0-9a-f]{40}", revision) and status in ("preview", "release"), "bad provenance")
    raw = {**catalog09.sections(), **outcomes09.sections(), "runtime": runtime()}
    require(set(raw) == set(SECTIONS), "wrong section set")
    sections = {k: seal(raw[k]) for k in SECTIONS}
    return dict(schema_version=1, tag=TAG, status=status, revision=revision, sections=sections)


def render(report):
    return (json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", action="store_true", help="use current committed evidence")
    mode.add_argument("--release", action="store_true", help="require exact tag and workspace version")
    mode.add_argument("--check", action="store_true", help="verify the archived preview without Git")
    parser.add_argument("--invariants", type=Path, help="also check fresh invariant observations")
    args = parser.parse_args()
    if args.invariants:
        current, recorded = (json.loads(p.read_bytes()) for p in
                             (args.invariants, EVIDENCE / "alpha/invariants.json"))
        current.pop("version")
        recorded.pop("version")
        # The historical probe predates the directory diagnostic. Authenticate
        # each probe independently and compare every scenario and consumer.
        for receipt, probe in ((recorded, outcomes09.PROBE),
                               (current, ROOT / "scripts/audit_saved_reports23.py")):
            require(receipt.pop("saved_probe_sha256") == sha256(probe.read_bytes()).hexdigest(),
                    "unexpected saved report probe")
        require(current == recorded, "invariant observations changed")
    if args.check:
        archived = PREVIEW.read_bytes()
        require(render(build(json.loads(archived)["revision"], "preview")) == archived, "stale preview")
        print(sha256(archived).hexdigest())
        return
    revision = git("rev-parse", "HEAD")
    require(not git("status", "--porcelain", "--untracked-files=all", "--", "bench", "docs/evidence",
                    "adler-core/data", "Cargo.toml", "scripts"), "uncommitted report inputs")
    if args.release:
        version = tomllib.loads((ROOT / "Cargo.toml").read_text())["workspace"]["package"]["version"]
        require("v" + version == TAG and git("rev-parse", "refs/tags/" + TAG + "^{commit}") == revision,
                "expected a clean checkout of " + TAG)
    sys.stdout.buffer.write(render(build(revision, "release" if args.release else "preview")))


if __name__ == "__main__":
    main()
