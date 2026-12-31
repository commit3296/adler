"""Offline stage 08 save/prune and immediate direct-read comparison.

Use Python 3.11+ on macOS or Linux. Each executable is an adler-server
release test binary with its Cargo JSON build log at <executable>.log.
Fresh test processes and reused test processes are separate series.
No OS page cache flush. The caller must explicitly attest isolation.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import signal
import statistics
import subprocess
import tempfile

import measure

TEST = "history_bench::stage08::retention_sample"
MODELS = {"baseline": 2, "candidate": 3}
METRICS = ("save_prune_ms", "direct_ms")
METHOD = {
    "cold": "fresh test process per sample, OS page cache uncontrolled",
    "warm": "one test process per round, arm and file count including warmups",
    "order": "alternate leading binary by round, also by iteration when cold",
    "save_prune_ms": "save plus retention, 200 overwrite, 201 insert and evict oldest",
    "direct_ms": "try_load immediately after retention, same process",
    "peak_rss_bytes": measure.METHOD["peak_rss_bytes"] + ", max including warmups",
    "fixture_sha256": measure.METHOD["fixture_sha256"],
    "median": measure.METHOD["median"],
    "p95": measure.METHOD["p95"],
}


def build_info(path):
    features = set()
    profiles = []
    with Path(str(path) + ".log").open() as log:
        for line in log:
            event = json.loads(line)
            if event["reason"] != "compiler-artifact":
                continue
            if event["target"]["name"] == "adler_core":
                features.add(tuple(sorted(event["features"])))
            if event["target"]["name"] == "adler_server" and event.get("executable"):
                profiles.append(event["profile"])
    if len(features) != 1 or "impersonate" not in next(iter(features)):
        raise ValueError("expected a single adler-core build with impersonate")
    if len(profiles) != 1 or profiles[0]["opt_level"] != "3" or not profiles[0]["test"]:
        raise ValueError("expected an optimized adler-server test binary")
    return {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "core_features": list(features.pop()), "profile": profiles[0]}


def summary(rows):
    if not rows:
        return {}
    result = {}
    for metric in METRICS:
        values = sorted(row[metric] for row in rows)
        result[metric] = {"median": statistics.median(values),
                          "p95": values[math.ceil(.95 * len(values)) - 1], "max": values[-1]}
    return result


def parse(output, repeats, model):
    rows = []
    operation = "setup"
    expected = ("save", "prune", "direct", "verify", "ok")
    step = 0
    for line in output.splitlines():
        # libtest may prefix the first marker with the test name.
        _, marker, payload = line.partition("SAVE08 ")
        if not marker:
            continue
        fields = payload.split()
        if len(fields) < 2 or not fields[0].isdecimal():
            return rows, "protocol"
        index, operation, *args = fields
        if int(index) != len(rows) + 1 or operation != expected[step] or len(rows) >= repeats:
            return rows, "protocol"
        step = (step + 1) % len(expected)
        if operation == "ok":
            if len(args) != 4 or not all(value.isdecimal() for value in args):
                return rows, "protocol"
            save, prune, direct, observed = map(int, args)
            if observed != model or min(save, prune, direct) <= 0:
                return rows, "validation"
            rows.append({"save_prune_ms": (save + prune) / 1e6, "direct_ms": direct / 1e6})
            operation = "cleanup" if len(rows) == repeats else "setup"
    return rows, operation


def invoke(binary, source, files, repeats, timeout, *, test=TEST, production=None):
    def expired(*_):
        raise TimeoutError

    # A file avoids pipe backpressure during wait4. The timed child creates
    # its own writable directory inside this disposable parent.
    with tempfile.TemporaryDirectory() as root, tempfile.TemporaryFile() as output:
        env = dict(TMPDIR=root, HOME=root, PATH=os.defpath, ADLER_BENCH_SOURCE=str(source),
                   ADLER_BENCH_FILES=str(files), ADLER_BENCH_REPEATS=str(repeats))
        if production is not None:
            env["ADLER_BENCH_CREATE"] = "true" if production else "false"
        with subprocess.Popen([binary, test, "--ignored", "--exact", "--nocapture"],
                              cwd=root, env=env, stdout=output, stderr=output) as child:
            previous = signal.signal(signal.SIGALRM, expired)
            timed_out = False
            try:
                signal.alarm(timeout)
                _, status, usage = os.wait4(child.pid, 0)
            except TimeoutError:
                timed_out = True
                os.kill(child.pid, signal.SIGKILL)
                _, status, usage = os.wait4(child.pid, 0)
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, previous)
            child.returncode = os.waitstatus_to_exitcode(status)
            output.seek(0)
            return (output.read().decode(errors="replace"), child.returncode, timed_out,
                    measure.rss_bytes(usage.ru_maxrss, platform.system()))


def run_pair(binaries, source, number, mode, files, samples, warmup, timeout, models=MODELS):
    total = warmup + samples
    repeats = total if mode == "warm" else 1
    runs = {key: dict(round=number, binary=key, mode=mode, files=files, peak_rss_bytes=0,
                      samples=[], failure=None) for key in MODELS}
    for offset in range(0, total, repeats):
        order = list(MODELS)
        if (offset + number) % 2 == 0:
            order.reverse()
        for name in order:
            run = runs[name]
            output, status, timed_out, rss = invoke(binaries[name], source, files, repeats, timeout)
            run["peak_rss_bytes"] = max(run["peak_rss_bytes"], rss)
            rows, operation = parse(output, repeats, models[name])
            for index, row in enumerate(rows, offset + 1):
                if index > warmup:
                    run["samples"].append(dict(run=index, **row))
            if timed_out or status or len(rows) != repeats or operation != "cleanup":
                run["failure"] = dict(operation=operation, run=min(total, offset + len(rows) + 1),
                                      timeout=timed_out, status=status)
                break
        else:
            continue
        break
    for run in runs.values():
        run["summary"] = summary(run["samples"])
    return list(runs.values())


def measure_all(args, source, *, models=MODELS):
    binaries = {name: getattr(args, name).resolve() for name in MODELS}
    builds = {name: build_info(path) for name, path in binaries.items()}
    for key in ("core_features", "profile"):
        if builds["baseline"][key] != builds["candidate"][key]:
            raise ValueError("mismatched " + key)
    if builds["baseline"]["sha256"] == builds["candidate"]["sha256"]:
        raise ValueError("expected distinct test binaries")
    fixture = measure.write_fixture(source, 200)
    result = dict(isolated=args.isolated, samples=args.samples, warmup=args.warmup,
                  rounds=args.rounds, timeout_seconds=args.timeout, machine=measure.machine(),
                  method=METHOD, builds=builds, fixture=fixture,
                  features=builds["baseline"]["core_features"], runs=[], complete=False, timeouts=0)
    for number in range(1, args.rounds + 1):
        for files in (200, 201):
            for mode in ("cold", "warm"):
                runs = run_pair(binaries, source, number, mode, files,
                                args.samples, args.warmup, args.timeout, models)
                result["runs"].extend(runs)
                failures = [r["failure"] for r in runs if r["failure"]]
                if failures:
                    result["timeouts"] += sum(f["timeout"] for f in failures)
                    return result
    if measure.fingerprint(source)["fixture_sha256"] != fixture["fixture_sha256"]:
        raise ValueError("fixture changed")
    result["complete"] = True
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--isolated", action="store_true", help="attest dedicated host")
    parser.add_argument("--samples", type=int, default=41)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--timeout", type=int, default=15, help="seconds per child process")
    args = parser.parse_args()
    if min(args.samples, args.rounds, args.timeout) < 1 or args.warmup < 0:
        parser.error("samples, rounds and timeout must be positive, warmup nonnegative")
    with tempfile.TemporaryDirectory() as root:
        result = measure_all(args, Path(root) / "fixture")
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0 if result["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
