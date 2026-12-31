"""Paired save/prune observations for paired24. Only paired24 may issue a gate."""
import re
import time

import measure
import save08

TEST = "history_bench::stage08::stage24::retention_sample"
ARMS = ("baseline", "candidate")


def parse(output, repeats, position, clock_offset):
    rows = []
    stage = "setup"
    steps = ("save", "prune", "direct", "verify", "ok")
    step = 0
    for line in output.splitlines():
        _, marker, payload = line.partition("SAVE24 ")
        if not marker:
            continue
        fields = payload.split()
        if (len(fields) < 2 or fields[0] != str(len(rows) + 1)
                or fields[1] != steps[step] or len(rows) == repeats):
            return rows, "protocol"
        stage = fields[1]
        step = (step + 1) % len(steps)
        if stage != "ok":
            if len(fields) != 2:
                return rows, "protocol"
            continue
        if (len(fields) != 10 or not all(s.isdecimal() for s in fields[2:-1])
                or not re.fullmatch("[0-9a-f]{64}", fields[-1])):
            return rows, "protocol"
        save, prune, direct, start, end, elapsed, pid = map(int, fields[2:-1])
        if (min(save, prune, direct, pid, start) <= 0 or start >= end
                or elapsed < save + prune + direct or (rows and start <= rows[-1]["ended_ns"])):
            return rows, "validation"
        # Project wall time onto the supervisor's monotonic clock using one
        # offset per process. The interval itself is measured by Rust Instant.
        mono = start + clock_offset
        rows.append(dict(save_ns=save, prune_ns=prune, direct_ns=direct,
                         save_prune_ms=(save + prune) / 1e6, direct_ms=direct / 1e6,
                         pid=pid, arm_order=position, result_sha256=fields[-1],
                         started_ns=start, ended_ns=end, monotonic_start_ns=mono,
                         monotonic_end_ns=mono + elapsed))
        stage = "cleanup" if len(rows) == repeats else "setup"
    return rows, stage


def run_pair(binaries, source, number, mode, files, args, *, production, reverse, progress=None):
    total = args.warmup + args.samples
    repeats = total if mode == "warm" else 1
    runs = {arm: dict(round=number, binary=arm, mode=mode, files=files, peak_rss_bytes=0,
                      samples=[], failure=None) for arm in ARMS}
    for offset in range(0, total, repeats):
        order = ARMS[::-1] if ((offset + number) % 2 == 0) != reverse else ARMS
        for position, arm in enumerate(order):
            run = runs[arm]
            clock_offset = time.monotonic_ns() - time.time_ns()
            output, status, timeout, rss = save08.invoke(
                binaries[arm], source, files, repeats, args.timeout, test=TEST, production=production)
            run["peak_rss_bytes"] = max(run["peak_rss_bytes"], rss)
            rows, stage = parse(output, repeats, position, clock_offset)
            for index, row in enumerate(rows, offset + 1):
                if index > args.warmup:
                    run["samples"].append(dict(run=index, **row))
            if timeout or status or stage != "cleanup" or len(rows) != repeats:
                run["failure"] = dict(operation=stage, run=min(total, offset + len(rows) + 1),
                                      timeout=timeout, status=status)
                break
        else:
            if progress and offset + repeats < total:
                progress(list(runs.values()))
            continue
        break
    for run in runs.values():
        run["summary"] = save08.summary(run["samples"])
    return list(runs.values())


def measure_all(args, source, *, production=False, reverse=False, same_build=False, checkpoint=None):
    binaries = {arm: getattr(args, arm).resolve() for arm in ARMS}
    builds = {arm: save08.build_info(path) for arm, path in binaries.items()}
    for key in ("core_features", "profile"):
        if builds["baseline"][key] != builds["candidate"][key]:
            raise ValueError("mismatched " + key)
    if (builds["baseline"]["sha256"] == builds["candidate"]["sha256"]) != same_build:
        raise ValueError("unexpected server build identity")
    fixture = measure.write_fixture(source, 200)
    method = dict(save08.METHOD, clock="UTC epoch ns and Instant interval on supervisor monotonic axis")
    if production:
        method["save_prune_ms"] = "owned production create with no-clobber, 199 to 200 and 200 to 201"
    result = dict(isolated=args.isolated, samples=args.samples, warmup=args.warmup,
                  rounds=args.rounds, timeout_seconds=args.timeout, machine=measure.machine(),
                  method=method, builds=builds, fixture=fixture, production=production,
                  reverse=reverse, same_build=same_build, features=builds["baseline"]["core_features"],
                  runs=[], complete=False, timeouts=0)

    def progress(partial):
        # Keep the latest cold pair on disk even when the next process is
        # interrupted. A warm interval always consists of one child per arm.
        checkpoint({**result, "runs": [*result["runs"], *partial]})

    for number in range(1, args.rounds + 1):
        for files in (200, 201):
            for mode in ("cold", "warm"):
                runs = run_pair(binaries, source, number, mode, files, args,
                                production=production, reverse=reverse,
                                progress=progress if checkpoint else None)
                result["runs"].extend(runs)
                failures = [run["failure"] for run in runs if run["failure"]]
                result["timeouts"] += sum(f["timeout"] for f in failures)
                if checkpoint:
                    checkpoint(result)
                if failures:
                    return result
    if measure.fingerprint(source) != {k: fixture[k] for k in ("fixture_sha256", "fixture_bytes")}:
        raise ValueError("fixture changed")
    result["complete"] = True
    if checkpoint:
        checkpoint(result)
    return result
