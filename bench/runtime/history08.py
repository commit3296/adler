"""Stage 08 read timings for three or four Adler builds. Only GETs on numeric loopback.

Cold means the first history request after readiness, without flushing the OS
page cache. Warm repeats it once in the same process on another connection.
The isolated flag is a host operator's assertion, never inferred from timing.
"""
import argparse
import errno
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import math
import os
from pathlib import Path
import random
import socket
import statistics
import subprocess
import tempfile
import time

import measure

VARIANTS = ("v19", "v20", "candidate")
FILES = 200
DIGEST = "a161d38211eda0a8fae2ac6f5f2e28969affb5b8372f22236eb76bc9ac75a22d"
EXPECTED = measure.record(FILES - 1)
ROUTES = {"list": "/api/scans", "get": "/api/scan/" + EXPECTED["scan_id"]}
OPERATIONS = [mode + "_" + route for route in ROUTES for mode in ("cold", "warm")]
METHOD = {
    "cold": "first history request after health check, OS page cache uncontrolled",
    "warm": "second request of the same resource in that process, new connection",
    "order": "rotate leading variant each run and round, reverse trailing variants after each cycle",
    "startup_ms": measure.METHOD["startup_ms"] + ", shared by both reads",
    "shutdown_ms": measure.METHOD["shutdown_ms"] + ", shared by both reads",
    "timeout_seconds": measure.TIMEOUT,
    "connect_ms": "open a new loopback TCP connection, included in headers_ms",
    "headers_ms": "new numeric loopback connection through receipt of HTTP headers",
    "body_ms": "remaining body read after headers, some bytes may already be buffered",
    "total_ms": "request start through last body byte, excludes JSON validation and close",
    "peak_rss_bytes": measure.METHOD["peak_rss_bytes"] + ", shared by both reads in a process",
    "p95": measure.METHOD["p95"],
    "fixture_sha256": measure.METHOD["fixture_sha256"],
}


def check_builds(binaries):
    for name, versions in (("v19", ("0.19.0",)), ("v20", ("0.20.0",)),
                           ("candidate", ("0.20.0", "0.21.0", "0.21.0-alpha"))):
        if binaries[name]["version"].splitlines()[0].removeprefix("adler ") not in versions:
            raise ValueError("unexpected version for " + name)
    if "before" in binaries and not binaries["before"]["version"].startswith("adler 0.20.0\n"):
        raise ValueError("unexpected pre-optimization build")
    for name in set(binaries) - {"v19"}:
        measure.check_compatible({"baseline": binaries["v19"], "candidate": binaries[name]})
    if len({b["sha256"] for b in binaries.values()}) != len(binaries):
        raise ValueError("distinct binaries required")


def check_response(route, payload):
    if route == "list":
        measure.check_history(payload, FILES)
        return
    if (not isinstance(payload, dict) or payload.get("status") != "finished"
            or any(payload.get(k) != EXPECTED[k] for k in ("username", "summary", "site_count"))
            or len(payload.get("outcomes", [])) != measure.SITES):
        raise ValueError("unexpected scan snapshot")
    for row, expected in zip(payload["outcomes"], EXPECTED["outcomes"], strict=True):
        if (not isinstance(row, dict) or row.get("reason") is not None
                or any(row.get(k) != v for k, v in expected.items())):
            raise ValueError("unexpected saved outcome")


def read(port, route, state):
    connection = HTTPConnection("127.0.0.1", port, timeout=measure.TIMEOUT)
    try:
        state["phase"] = "connect"
        start = time.perf_counter_ns()
        connection.connect()
        connected = time.perf_counter_ns()
        state["phase"] = "send"
        connection.request("GET", ROUTES[route], headers={"Connection": "close"})
        state["phase"] = "headers"
        response = connection.getresponse()
        headers = time.perf_counter_ns()
        if response.status != 200:
            raise ValueError(f"HTTP {response.status}")
        state["phase"] = "body"
        data = response.read()
        end = time.perf_counter_ns()
    finally:
        connection.close()
    state["phase"] = "validation"
    check_response(route, json.loads(data))
    return {"connect_ms": (connected - start) / 1e6, "digest": hashlib.sha256(data).hexdigest(),
            "started_ns": start, "ended_ns": end, "total_ns": end - start,
            "total_ms": (end - start) / 1e6, "headers_ms": (headers - start) / 1e6,
            "body_ms": (end - headers) / 1e6, "bytes": len(data)}


def listener_port(ports):
    for port in ports:
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError as exc:
                if port and exc.errno == errno.EADDRINUSE:
                    continue
                raise
            return sock.getsockname()[1]
    raise OSError(errno.EADDRINUSE, "no unused loopback listener port")


def trial(binary, version, directory, env, route, state, completed, *, ports=None):
    state.update(operation=route, phase="bind")
    port = listener_port(ports if ports is not None else (0,))
    if ports is not None:
        state["listener_port"] = port
    state["phase"] = "spawn"
    command = [binary, "--web", "--web-bind", f"127.0.0.1:{port}", "--scans-dir", directory]
    started = time.perf_counter_ns()
    with subprocess.Popen(command, cwd=directory.parent, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        try:
            state["phase"] = "readiness"
            measure.ready(server, port, version)
            startup = (time.perf_counter_ns() - started) / 1e6
            for mode in ("cold", "warm"):
                op = mode + "_" + route
                state["operation"] = op
                completed[op] = dict(startup_ms=startup, **read(port, route, state))
            state.update(operation=route, phase="shutdown")
            usage = measure.shutdown(server)
            for row in completed.values():
                row.update(peak_rss_bytes=usage["peak_rss_bytes"], shutdown_ms=usage["shutdown_ms"])
        finally:
            if server.returncode is None:
                server.kill()


def summarize(rows):
    result = {"count": len(rows)}
    for metric in ("total_ms", "headers_ms", "body_ms", "peak_rss_bytes", "startup_ms", "shutdown_ms"):
        values = sorted(row[metric] for row in rows if metric in row)
        if values:
            result[metric] = {"median": statistics.median(values),
                              "p95": values[math.ceil(.95 * len(values)) - 1],
                              "max": values[-1], "count": len(values)}
    return result


def order(index, variants=VARIANTS):
    first = index % len(variants)
    seq = variants[first:] + variants[:first]
    return seq if (index // len(variants)) % 2 == 0 else seq[:1] + seq[:0:-1]


def checkpoint(path, report):
    if path:
        tmp = path.with_suffix(path.suffix + ".part")
        tmp.write_text(json.dumps(report, allow_nan=False) + "\n", encoding="utf-8")
        tmp.replace(path)


def verify_projection(expected, route, completed):
    # Identical bytes cover all fields including revisions, execution and
    # confidence. Exclude the archived releases with older wire contracts.
    for op in ("cold_" + route, "warm_" + route):
        digest = completed[op]["digest"]
        if digest != expected.setdefault(route, digest):
            raise ValueError("response changed for " + op)


def compare(paths, root, args, *, validate=check_builds, binding=None):
    env = {"HOME": str(root), "XDG_CACHE_HOME": str(root), "XDG_CONFIG_HOME": str(root),
           "PATH": os.defpath}
    variants = tuple(paths) if "baseline" in paths else VARIANTS + (("before",) if "before" in paths else ())
    binaries = {k: measure.identify(paths[k], env) for k in variants}
    validate(binaries)
    directory = root / "history"
    fixture = measure.write_fixture(directory, FILES)
    if fixture["fixture_sha256"] != DIGEST:
        raise ValueError("fixture changed from release baseline")
    report = dict(schema_version=1, samples=args.samples, warmup=args.warmup,
                  isolated=args.isolated, machine=measure.machine(), method=METHOD,
                  binaries=binaries, fixture=fixture, rounds=[], complete=False, timeouts=0)
    if binding:
        report.update(schema_version=2, binding=binding, pauses_ns=[])
        checkpoint(args.checkpoint, report)
    options = {}
    if "baseline" in paths:
        # Keep the paired run's listeners below common ephemeral ranges.
        # Only skip occupied ports before spawn. Never retry a timed request.
        pool = list(range(10000, 30000))
        random.SystemRandom().shuffle(pool)
        options["ports"] = iter(pool)
        report["method"] = dict(METHOD, listener="unique shuffled loopback ports 10000-29999",
                                inter_round_seconds=35)
    for number in range(1, args.rounds + 1):
        # Separate bursts of loopback connections outside all timed intervals.
        # No retries, no pauses between arms, and no changes to warmups.
        if number > 1 and "baseline" in paths:
            pause_start = time.monotonic_ns()
            time.sleep(report["method"]["inter_round_seconds"])
            if binding:
                report["pauses_ns"].append(time.monotonic_ns() - pause_start)
        samples = {k: {op: [] for op in OPERATIONS} for k in variants}
        entry = dict(round=number, samples=samples, failures=[], timeouts=0, complete=False)
        report["rounds"].append(entry)
        for run in range(1, args.samples + args.warmup + 1):
            for route in ROUTES:
                for position, k in enumerate(order(run + number - 2, variants)):
                    version = binaries[k]["version"].splitlines()[0].removeprefix("adler ")
                    state = dict(variant=k, run=run, warmup=run <= args.warmup)
                    completed = {}
                    started = time.perf_counter_ns()
                    try:
                        trial(paths[k], version, directory, env, route, state, completed, **options)
                        if "baseline" in paths or ("before" in paths and k in ("before", "candidate")):
                            state.update(operation=route, phase="parity")
                            verify_projection(report.setdefault("response_sha256", {}), route, completed)
                    except (OSError, RuntimeError, HTTPException, ValueError, TypeError) as exc:
                        timeout = isinstance(exc, TimeoutError)
                        entry["failures"].append(dict(
                            state, timeout=timeout, trial_ms=(time.perf_counter_ns() - started) / 1e6,
                            message=f"{type(exc).__name__}: {exc}"))
                        entry["timeouts"] += int(timeout)
                        report["timeouts"] += int(timeout)
                    if run > args.warmup:
                        for op, values in completed.items():
                            if binding:
                                values["arm_order"] = position
                            else:
                                for key in ("digest", "started_ns", "ended_ns", "total_ns"):
                                    values.pop(key, None)
                            samples[k][op].append(dict(run=run, **values))
                    if measure.fingerprint(directory)["fixture_sha256"] != DIGEST:
                        report["invalid"] = dict(state, message="fixture changed during measurement")
                        return report
                if binding:
                    checkpoint(args.checkpoint, report)
            if not binding:
                checkpoint(args.checkpoint, report)
        entry["summary"] = {k: {op: summarize(rows) for op, rows in group.items()}
                            for k, group in samples.items()}
        entry["complete"] = not entry["failures"] and all(
            len(rows) == args.samples for group in samples.values() for rows in group.values())
    if any(measure.identify(paths[k], env) != binaries[k] for k in variants):
        report["invalid"] = "binary changed during measurement"
    else:
        report["complete"] = all(r["complete"] for r in report["rounds"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in VARIANTS:
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--before", type=Path, help="compare exact responses with stage 08")
    parser.add_argument("--samples", type=int, default=41)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--checkpoint", type=Path, help="atomic partial JSON after each paired run")
    parser.add_argument("--isolated", action="store_true", help="attest to an isolated host")
    args = parser.parse_args()
    if args.samples < 1 or args.rounds < 1 or args.warmup < 0:
        parser.error("samples and rounds must be positive, warmup nonnegative")
    paths = {name: getattr(args, name).resolve(strict=True) for name in VARIANTS}
    if args.before:
        paths["before"] = args.before.resolve(strict=True)
    if args.checkpoint and args.checkpoint.resolve() in paths.values():
        parser.error("checkpoint must not overwrite an executable")
    with tempfile.TemporaryDirectory() as tmp:
        result = compare(paths, Path(tmp), args)
    checkpoint(args.checkpoint, result)
    print(json.dumps(result, allow_nan=False))
    if not result["complete"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
