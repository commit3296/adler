"""Compare two local Adler Web binaries with synthetic history on loopback.

Only GET /api/health and GET /api/scans are issued. No scans are started.
Requires Python 3.11+ on macOS or Linux. Run in a dedicated CLI process.
"""
import argparse
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import math
import os
from pathlib import Path
import platform
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time

RUNS = ("baseline", "candidate")
WORKLOADS = {"idle": 0, "history": 200}
SITES = 32
TIMEOUT = 15
METHOD = {
    "order": "fresh process per sample, alternating which binary runs first per pair",
    "startup_ms": "spawn through first successful GET /api/health, 100 ms health timeout, 1 ms retry interval",
    "history_ms": "one GET /api/scans through last response byte, new loopback connection",
    "shutdown_ms": "SIGTERM after last response validation to blocking wait4 return",
    "cpu_ms": "whole child lifetime, wait4 user + system CPU time",
    "peak_rss_bytes": "wait4 ru_maxrss, bytes on macOS, KiB multiplied by 1024 on Linux",
    "fixture_sha256": "sorted UTF-8 filenames and file bytes, each terminated with NUL",
    "median": "middle value or mean of two middle values",
    "p95": "nearest rank ceil(0.95 * n)",
}


def machine():
    system = platform.system()
    if system == "Darwin":
        def sysctl(key):
            return subprocess.check_output(["/usr/sbin/sysctl", "-n", key], text=True).strip()

        cpu = sysctl("machdep.cpu.brand_string")
        memory = int(sysctl("hw.memsize"))
        name = "macOS " + platform.mac_ver()[0]
    elif system == "Linux":
        info = Path("/proc/cpuinfo").read_text().splitlines()
        cpu = next((line.split(":", 1)[1].strip() for line in info
                    if line.startswith("model name") and ":" in line), platform.machine())
        memory = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        name = "Linux " + platform.release()
    else:
        raise ValueError("wait4 measurement supports only macOS and Linux")
    return {"os": name, "arch": platform.machine(), "cpu": cpu, "logical_cpus": os.cpu_count(),
            "memory_bytes": memory, "python": platform.python_version()}


def record(index):
    return {
        "schema_version": 5, "scan_id": f"{index:012}", "username": "fixture",
        "created_at_ms": 1700000000000 + index, "elapsed_ms": 1, "site_count": SITES,
        "summary": {"found": SITES, "not_found": 0, "uncertain": 0},
        "outcomes": [
            {"site": f"Fixture {n}", "url": f"https://example.invalid/{n}", "kind": "found",
             "elapsed_ms": 1, "evidence": ["Synthetic record"]}
            for n in range(SITES)
        ],
    }


def fingerprint(directory):
    digest = hashlib.sha256()
    size = 0
    for path in sorted(directory.iterdir()):
        data = path.read_bytes()
        size += len(data)
        digest.update(path.name.encode("utf-8") + b"\0" + data + b"\0")
    return {"fixture_sha256": digest.hexdigest(), "fixture_bytes": size}


def write_fixture(directory, count):
    directory.mkdir()
    for i in range(count):
        row = record(i)
        (directory / f"{row['scan_id']}.json").write_bytes(
            json.dumps(row, sort_keys=True, separators=(",", ":")).encode("utf-8")
        )
    return {"files": count, "outcomes_per_file": SITES if count else 0, **fingerprint(directory)}


def check_history(rows, count):
    if not isinstance(rows, list) or len(rows) != count:
        raise ValueError("incomplete history")
    for i, row in enumerate(reversed(rows)):
        if (not isinstance(row, dict) or row.get("scan_id") != f"{i:012}"
                or row.get("username") != "fixture" or row.get("status") != "finished"
                or row.get("site_count") != SITES or row.get("started_at_ms") != 1700000000000 + i
                or row.get("summary") != {"found": SITES, "not_found": 0, "uncertain": 0}):
            raise ValueError(f"unexpected history record or ordering at index {i}")


def summarize(samples):
    if not samples:
        raise ValueError("no samples")
    keys = set(samples[0])
    required = {"startup_ms", "shutdown_ms", "cpu_ms", "peak_rss_bytes"}
    if keys != required and keys != required | {"history_ms"}:
        raise ValueError("unexpected metrics")
    for sample in samples:
        if set(sample) != keys or any(type(v) not in (int, float) or not math.isfinite(v)
                                      or v <= 0 for v in sample.values()):
            raise ValueError("invalid or inconsistent sample")
    result = {}
    for key in sorted(keys):
        values = sorted(s[key] for s in samples)
        result[key] = {"median": statistics.median(values),
                       "p95": values[math.ceil(0.95 * len(values)) - 1], "max": values[-1]}
    return result


def get(port, path, timeout=TIMEOUT):
    connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request("GET", path, headers={"Connection": "close"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"{path} returned HTTP {response.status}")
        return response.read()
    finally:
        connection.close()


def ready(server, port, version):
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"Adler exited during startup, status {server.returncode}")
        try:
            health = json.loads(get(port, "/api/health", timeout=0.1))
        except (ConnectionRefusedError, TimeoutError):
            time.sleep(0.001)
            continue
        if not isinstance(health, dict) or health.get("ok") is not True or health.get("version") != version:
            raise ValueError("unexpected Adler health response")
        return
    raise TimeoutError("Adler did not become ready")


def rss_bytes(maxrss, system):
    if system not in ("Darwin", "Linux"):
        raise ValueError("unknown RSS unit")
    return maxrss if system == "Darwin" else maxrss * 1024


def shutdown(server):
    def expired(*_):
        raise TimeoutError("Adler did not exit after SIGTERM")

    if server.poll() is not None:
        raise RuntimeError("Adler exited before SIGTERM")
    # Blocking wait4 returns this process's own usage. Polling wait() would
    # both bias short shutdown times and lose the per-child resource counters.
    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.alarm(TIMEOUT)
        start = time.perf_counter_ns()
        os.kill(server.pid, signal.SIGTERM)
        _, status, usage = os.wait4(server.pid, 0)
        latency = time.perf_counter_ns() - start
        server.returncode = os.waitstatus_to_exitcode(status)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    if server.returncode:
        raise RuntimeError(f"unclean shutdown, status {server.returncode}")
    return {"shutdown_ms": latency / 1e6, "cpu_ms": (usage.ru_utime + usage.ru_stime) * 1000,
            "peak_rss_bytes": rss_bytes(usage.ru_maxrss, platform.system())}


def sample(binary, version, directory, count, env):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    command = [binary, "--web", "--web-bind", f"127.0.0.1:{port}", "--scans-dir", directory]
    start = time.perf_counter_ns()
    with subprocess.Popen(command, cwd=directory.parent, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        try:
            ready(server, port, version)
            metrics = {"startup_ms": (time.perf_counter_ns() - start) / 1e6}
            if count:
                start = time.perf_counter_ns()
                body = get(port, "/api/scans")
                metrics["history_ms"] = (time.perf_counter_ns() - start) / 1e6
                check_history(json.loads(body), count)
            return {**metrics, **shutdown(server)}
        finally:
            if server.returncode is None:
                server.kill()


def identify(binary, env):
    with binary.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    version = subprocess.check_output([binary, "--version"], env=env, text=True, timeout=TIMEOUT).strip()
    if not version.startswith("adler "):
        raise ValueError("expected adler --version")
    return {"sha256": digest, "version": version}


def check_compatible(binaries):
    """Reject mismatched or unreported target triples and feature selections."""
    for field in ("target", "features"):
        values = []
        for key in RUNS:
            lines = binaries[key]["version"].splitlines()
            entries = [line.split(":", 1)[1].strip() for line in lines
                       if line.startswith(field + ":")]
            if len(entries) != 1 or not entries[0] or entries[0] == "<unknown>":
                raise ValueError(f"invalid {field} in {key} --version")
            values.append(entries[0])
        if values[0] != values[1]:
            raise ValueError(f"{field} mismatch: {values[0]} vs {values[1]}")


def compare(paths, profile, samples, warmup, root):
    if samples < 1 or warmup < 0:
        raise ValueError("samples must be positive and warmup nonnegative")
    env = {"HOME": str(root), "XDG_CACHE_HOME": str(root), "PATH": os.defpath}
    report = {"schema_version": 1, "profile": profile, "samples": samples, "warmup": warmup,
              "machine": machine(), "method": METHOD,
              "binaries": {key: identify(paths[key], env) for key in RUNS}, "workloads": {}}
    check_compatible(report["binaries"])
    for label, count in WORKLOADS.items():
        directory = root / label
        workload = write_fixture(directory, count)
        recorded = {key: [] for key in RUNS}
        for index in range(-warmup, samples):
            for key in (RUNS if index % 2 == 0 else RUNS[::-1]):
                version = report["binaries"][key]["version"].splitlines()[0].removeprefix("adler ")
                try:
                    measurement = sample(paths[key], version, directory, count, env)
                except (OSError, RuntimeError, HTTPException) as exc:
                    raise RuntimeError(f"{label}/{key} run {index + warmup + 1}: {exc}") from exc
                if fingerprint(directory)["fixture_sha256"] != workload["fixture_sha256"]:
                    raise ValueError("benchmark fixture changed")
                if index >= 0:
                    recorded[key].append(measurement)
        for key, data in recorded.items():
            workload[key] = {"samples": data, "summary": summarize(data)}
        report["workloads"][label] = workload
    if any(identify(paths[key], env) != report["binaries"][key] for key in RUNS):
        raise ValueError("binary changed during measurement")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in RUNS:
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--profile", required=True, choices=("debug", "release"))
    parser.add_argument("--samples", type=int, default=21)
    parser.add_argument("--warmup", type=int, default=2)
    args = parser.parse_args()
    try:
        paths = {key: getattr(args, key).resolve(strict=True) for key in RUNS}
        with tempfile.TemporaryDirectory() as root:
            result = compare(paths, args.profile, args.samples, args.warmup, Path(root))
        print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, HTTPException) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
