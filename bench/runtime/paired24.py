"""Verify and collect v0.24 paired histories. See paired24.md for the freeze procedure."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from budget08 import require, stats
import history08
import measure
import paired12
import save08

HERE = Path(__file__).resolve().parent
RUST = HERE.parents[1] / "adler-server/src/history_bench"
ARMS = ("baseline", "candidate")
STABLE = "2bdbde996d2985d7cca644c2527fc4426c536b82"
PUBLISHED = "b1e16d2b449f22561d4f55daf1908ec37709f2be7bb5ca55084276ada541671e"
TARGET = "aarch64-apple-darwin"
FIXTURE = dict(files=200, outcomes_per_file=32, fixture_sha256=history08.DIGEST, fixture_bytes=795800)
RESPONSES = dict(list="8f66ef091bcd928b0758a16df2480d636c1ec43b61129d971ce547b1adc6b450",
                 get="327e86b1f81ff62a2f0d72f468504cc0629f000b4ccf87135925e37f06931a9b")
REVISIONS = {"200": "f07d0cbbb97c8f239fc3658db2f45553ba31145d6527bdb50fb1bb32ed71ef29",
             "201": "034807f298612ffcbb9c3acb7095edf90a232a374987f8823d3b0201c59c10a4"}
PLAN = dict(samples=41, warmup=3, rounds=3, timeout_seconds=15, inter_round_seconds=35,
            read_order=history08.METHOD["order"], save_order=save08.METHOD["order"],
            max_increase_percent=10, production_comparisons=24, historical_comparisons=36)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def harness():
    files = [HERE / name for name in ("measure.py", "history08.py", "save08.py", "save24.py",
                                      "budget08.py", "paired24.py")]
    files.extend([RUST / "stage08.rs", RUST / "stage08/stage24.rs"])
    return {path.name: sha(path) for path in files}


def compiler(path):
    # Rust standard library source references include the full compiler revision.
    commits = set(re.findall(rb"/rustc/([a-f0-9]{40})/", path.read_bytes()))
    require(len(commits) == 1, "missing or ambiguous compiler revision")
    return commits.pop().decode()


def server_identity(path):
    output = subprocess.check_output(
        [path, "history_bench::stage08::stage24::identity", "--ignored", "--exact", "--nocapture"],
        text=True, timeout=15, stderr=subprocess.STDOUT)
    matches = re.findall(r"IDENTITY24 (\S+) (\S+) (\S+) (\S+)", output)
    require(len(matches) == 1 and "1 passed" in output, "server lacks build identity")
    sources = re.findall(r"HARNESS24 (\S+) (\S+)", output)
    require(len(sources) == 1, "missing server harness identity")
    version, commit, rustc, target = matches[0]
    return dict(version=version, commit=commit, rustc=rustc, target=target,
                compiler=compiler(path), log_sha256=sha(Path(str(path) + ".log")),
                harness=dict(zip(("stage08.rs", "stage24.rs"), sources[0], strict=True)))


def identify(args, commit, run_id):
    servers = {a: getattr(args, a).resolve() for a in ARMS}
    info = {a: server_identity(path) for a, path in servers.items()}
    clis = dict(baseline=args.previous.resolve(), candidate=args.current.resolve())
    manifest = dict(schema=1, run_id=run_id, target=TARGET, harness=harness(), plan=PLAN,
                    fixture=FIXTURE, response_sha256=RESPONSES, revisions=REVISIONS, machine=measure.machine(),
                    commits=dict(baseline=STABLE, candidate=commit), server_identity=info,
                    cli_compilers={a: compiler(p) for a, p in clis.items()},
                    binaries={a: measure.identify(p, {}) for a, p in clis.items()},
                    builds={a: save08.build_info(p) for a, p in servers.items()})
    validate(manifest)
    return manifest


def validate(m):
    require(m["schema"] == 1 and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", m["run_id"]), "run ID")
    require(m["target"] == TARGET and m["machine"]["arch"] == "arm64"
            and m["machine"]["os"].startswith("macOS "), "wrong host or target")
    require(m["plan"] == PLAN and m["fixture"] == FIXTURE and m["response_sha256"] == RESPONSES,
            "unreviewed plan or input")
    require(m["revisions"] == REVISIONS, "wrong persistence revisions")
    require(m["harness"] == harness(), "changed harness")
    for field in ("binaries", "builds", "server_identity", "commits", "cli_compilers"):
        require(set(m[field]) == set(ARMS), "missing or duplicate arm")
    require(m["commits"]["baseline"] == STABLE and m["commits"]["candidate"] != STABLE, "commit")
    require(m["binaries"]["baseline"]["sha256"] == PUBLISHED, "wrong stable CLI")
    measure.check_compatible(m["binaries"])
    hashes = set()
    for arm in ARMS:
        cli, server = m["binaries"][arm], m["builds"][arm]
        info, commit = m["server_identity"][arm], m["commits"][arm]
        expected = ("0.23.0",) if arm == "baseline" else ("0.24.0-rc.1", "0.24.0")
        require(info["version"] in expected and info["commit"] == commit and info["target"] == TARGET,
                "wrong server identity")
        require(info["harness"] == {k: m["harness"][k] for k in ("stage08.rs", "stage24.rs")},
                "wrong Rust harness")
        require(re.fullmatch(r"\d+\.\d+\.\d+", info["rustc"]), "compiler version")
        for revision in (commit, info["compiler"], m["cli_compilers"][arm]):
            require(re.fullmatch(r"[a-f0-9]{40}", revision), "invalid revision")
        require(cli["version"].splitlines() == [
            "adler " + info["version"], "commit:   " + commit[:12],
            "target:   " + TARGET, "features: impersonate"], "wrong CLI identity")
        require(server["core_features"] == ["impersonate"] and server["profile"]["opt_level"] == "3"
                and server["profile"]["test"] is True and not server["profile"]["debug_assertions"],
                "wrong profile")
        for checksum in (cli["sha256"], server["sha256"], info["log_sha256"]):
            require(re.fullmatch(r"[a-f0-9]{64}", checksum), "missing digest")
            hashes.add(checksum)
    require(len(hashes) == 6, "duplicate builds or logs")
    for field in ("rustc", "compiler"):
        require(m["server_identity"]["baseline"][field] == m["server_identity"]["candidate"][field],
                "different server compilers")
    require(m["builds"]["baseline"]["profile"] == m["builds"]["candidate"]["profile"],
            "different profiles")


def bind(manifest, name):
    return dict(run_id=manifest["run_id"], manifest_sha256=digest(manifest), series=name)


def compare(number, operation, values):
    # Keep integer nanoseconds through selection and threshold comparison.
    times = {arm: stats([{"ns": t} for t in samples], "ns") for arm, samples in values.items()}
    before, after = times["baseline"], times["candidate"]
    fields = ("median", "p95")
    return dict(round=number, operation=operation, times_ns=times,
                change_percent={k: round((after[k] - before[k]) * 100 / before[k], 4) for k in fields},
                missed=[k for k in fields if after[k] * 10 > before[k] * 11])


def check_series(m, name, series):
    require(series["binding"] == bind(m, name), "mixed campaigns")
    require(series["complete"] is True and series["isolated"] is True and series["timeouts"] == 0
            and "invalid" not in series, "incomplete, invalid or shared run")
    require(series["fixture"] == FIXTURE and series["machine"] == m["machine"], "fixture or host changed")
    require((series["samples"], series["warmup"]) == (41, 3), "wrong repetitions")


def check_rows(rows):
    require([r["run"] for r in rows] == list(range(4, 45)), "missing or repeated sample")


def read_comparisons(m, reads):
    check_series(m, "reads", reads)
    require(reads["binaries"] == m["binaries"] and reads["response_sha256"] == RESPONSES, "CLI or response")
    require(reads["method"]["inter_round_seconds"] == 35 and reads["method"]["timeout_seconds"] == 15
            and reads["method"]["order"] == PLAN["read_order"] and len(reads["pauses_ns"]) == 2
            and all(type(t) is int and t >= 35_000_000_000 for t in reads["pauses_ns"]), "wrong schedule")
    require([r["round"] for r in reads["rounds"]] == [1, 2, 3], "wrong read rounds")
    for entry in reads["rounds"]:
        n = entry["round"]
        require(entry["complete"] and not entry["failures"] and not entry["timeouts"], "read failure")
        require(set(entry["samples"]) == set(ARMS), "unexpected read arm")
        for arm in ARMS:
            require(set(entry["samples"][arm]) == set(history08.OPERATIONS), "wrong operations")
        for op in history08.OPERATIONS:
            values = {}
            for arm in ARMS:
                rows = entry["samples"][arm][op]
                check_rows(rows)
                for row in rows:
                    require(row["arm_order"] == history08.order(row["run"] + n - 2, ARMS).index(arm),
                            "read order")
                    require(row["digest"] == RESPONSES[op.split("_")[1]], "response parity")
                    require(type(row["total_ns"]) is int and row["total_ms"] == row["total_ns"] / 1e6
                            and row["ended_ns"] - row["started_ns"] == row["total_ns"], "read timing")
                values[arm] = [r["total_ns"] for r in rows]
            yield compare(n, op, values)


def save_comparisons(m, name, series):
    check_series(m, name, series)
    require(series["production"] is (name == "production") and series["reverse"] is False
            and series["same_build"] is False, "diagnostic series or wrong workload")
    require(series["builds"] == m["builds"] and series["timeout_seconds"] == 15
            and series["method"]["order"] == PLAN["save_order"] and series["features"] == ["impersonate"]
            and series["rounds"] == 3, "wrong save binaries or schedule")
    pairs = {(run["round"], run["mode"], run["files"], run["binary"]): run for run in series["runs"]}
    require(len(pairs) == len(series["runs"]) == 24, "missing or duplicate save pair")
    for n in (1, 2, 3):
        for mode in ("cold", "warm"):
            for files in (200, 201):
                values = {"save_prune": {}, "direct": {}}
                for arm in ARMS:
                    run = pairs[n, mode, files, arm]
                    require(run["failure"] is None, "failed save arm")
                    rows = run["samples"]
                    check_rows(rows)
                    for row in rows:
                        offset = row["run"] - 1 if mode == "cold" else 0
                        order = ARMS if (offset + n) % 2 else ARMS[::-1]
                        require(row["arm_order"] == order.index(arm), "save order")
                        require(all(type(row[key]) is int and row[key] > 0
                                    for key in ("save_ns", "prune_ns", "direct_ns", "pid",
                                                "started_ns", "ended_ns", "monotonic_start_ns",
                                                "monotonic_end_ns")), "invalid raw timing")
                        interval = row["monotonic_end_ns"] - row["monotonic_start_ns"]
                        require(row["ended_ns"] > row["started_ns"]
                                and interval >= row["save_ns"] + row["prune_ns"] + row["direct_ns"],
                                "invalid interval")
                        require(row["result_sha256"] == REVISIONS[str(files)], "save parity")
                        require(row["save_prune_ms"] == (row["save_ns"] + row["prune_ns"]) / 1e6
                                and row["direct_ms"] == row["direct_ns"] / 1e6, "wrong phase total")
                    values["save_prune"][arm] = [r["save_ns"] + r["prune_ns"] for r in rows]
                    values["direct"][arm] = [r["direct_ns"] for r in rows]
                for metric, samples in values.items():
                    yield compare(n, f"{mode}_{metric}_{files}", samples)


def budget(manifest, reads, saves, production):
    try:
        validate(manifest)
        historical = [*read_comparisons(manifest, reads), *save_comparisons(manifest, "saves", saves)]
        creates = list(save_comparisons(manifest, "production", production))
        require((len(historical), len(creates)) == (36, 24), "missing comparisons")
        # JSON serialization rejects non-finite values even in auxiliary telemetry.
        receipts = {name: digest(result) for name, result in
                    (("reads", reads), ("saves", saves), ("production", production))}
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError("invalid or missing paired input") from exc

    def verdict(rows):
        missed = sum(bool(r["missed"]) for r in rows)
        return dict(comparisons=rows, missed=missed, within_budget=not missed)

    return dict(manifest_sha256=digest(manifest), run_id=manifest["run_id"], receipts=receipts,
                historical=verdict(historical), production=verdict(creates))


def read(path):
    def unique(items):
        fields = dict(items)
        require(len(fields) == len(items), "duplicate JSON key")
        return fields

    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def check_artifacts(args, expected):
    actual = identify(args, expected["commits"]["candidate"], expected["run_id"])
    require(digest(actual) == digest(expected), "artifact or host changed from frozen manifest")


def collect_saves(args, manifest, name):
    import save24

    def checkpoint(result):
        result["binding"] = bind(manifest, name) if manifest else {"series": "diagnostic"}
        history08.checkpoint(args.output / (name + ".json"), result)

    with tempfile.TemporaryDirectory() as tmp:
        result = save24.measure_all(args, Path(tmp) / "fixture", production=name == "production",
                                    reverse=args.reverse, same_build=args.same_build, checkpoint=checkpoint)
    checkpoint(result)
    return result


def run(args):
    require(args.isolated, "dedicated host confirmation required")
    manifest = read(args.manifest)
    args.output.mkdir()
    check_artifacts(args, manifest)
    history08.checkpoint(args.output / "before.json", manifest)
    try:
        args.checkpoint = args.output / "reads.json"
        paths = dict(baseline=args.previous.resolve(), candidate=args.current.resolve())

        def check_cli(data):
            require(data == manifest["binaries"], "changed CLI")

        with tempfile.TemporaryDirectory() as tmp:
            reads = history08.compare(paths, Path(tmp), args, validate=check_cli, binding=bind(manifest, "reads"))
        history08.checkpoint(args.checkpoint, reads)
        require(reads["complete"], "read series incomplete")
        saves = collect_saves(args, manifest, "saves")
        require(saves["complete"], "save series incomplete")
        production = collect_saves(args, manifest, "production")
        require(production["complete"], "production series incomplete")
    finally:
        check_artifacts(args, manifest)
        history08.checkpoint(args.output / "after.json", manifest)
    result = budget(manifest, reads, saves, production)
    history08.checkpoint(args.output / "budget.json", result)
    return result


def replay(pin, directory):
    manifest = read(pin)
    for name in ("before", "after"):
        require(digest(read(directory / (name + ".json"))) == digest(manifest), "build identity changed")
    result = budget(manifest, *(read(directory / (name + ".json")) for name in ("reads", "saves", "production")))
    require(digest(result) == digest(read(directory / "budget.json")), "altered receipt or budget")
    return result


def legacy(root):
    summary = {}
    for name in ("performance", "native", "quiet"):
        folder = root / name
        result = paired12.budget(read(folder / "reads.json"), read(folder / "saves.json"))
        require(result == read(folder / "budget.json") and len(result["comparisons"]) == 36, name)
        summary[name] = dict(comparisons=36, missed=result["missed"], budget_sha256=sha(folder / "budget.json"))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("freeze", "run", "replay", "legacy", "diagnose"):
        cmd = commands.add_parser(action)
        if action in ("freeze", "run"):
            cmd.add_argument("previous", type=Path)
            cmd.add_argument("current", type=Path)
        if action in ("freeze", "run", "diagnose"):
            cmd.add_argument("baseline", type=Path)
            cmd.add_argument("candidate", type=Path)
        if action in ("freeze", "run", "replay"):
            cmd.add_argument("manifest", type=Path)
        if action == "freeze":
            cmd.add_argument("--candidate-commit", required=True)
            cmd.add_argument("--run-id", required=True)
        if action == "run":
            cmd.add_argument("--output", required=True, type=Path)
            cmd.add_argument("--isolated", action="store_true")
        elif action != "freeze":
            cmd.add_argument("output", type=Path)
        if action == "diagnose":
            cmd.add_argument("--reverse", action="store_true")
            cmd.add_argument("--same-build", action="store_true")
            cmd.set_defaults(isolated=False)
        else:
            cmd.set_defaults(reverse=False, same_build=False)
    args = parser.parse_args()
    args.samples, args.warmup, args.rounds, args.timeout = 41, 3, 3, 15
    if args.action == "legacy":
        print(json.dumps(legacy(args.output), indent=2))
    elif args.action == "freeze":
        manifest = identify(args, args.candidate_commit, args.run_id)
        with args.manifest.open("x") as file:
            json.dump(manifest, file, indent=2, allow_nan=False)
            file.write("\n")
        print(digest(manifest))
    elif args.action == "diagnose":
        require(args.reverse or args.same_build, "choose a diagnostic")
        if args.same_build:
            args.baseline = args.candidate
        args.output.mkdir()
        for name in ("saves", "production"):
            require(collect_saves(args, None, name)["complete"], "failed diagnostic")
    else:
        result = run(args) if args.action == "run" else replay(args.manifest, args.output)
        print(json.dumps({key: result[key]["missed"] for key in ("historical", "production")}))
        if not all(result[k]["within_budget"] for k in ("historical", "production")):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
