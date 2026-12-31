"""Run paired24 with interval-aligned macOS host counters in a separate JSONL file."""
import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import re
import selectors
import subprocess
import sys
import time


def readings(pipe, disk):
    """Skip repeated headers. Reject buffered, missing or malformed samples."""
    with selectors.DefaultSelector() as sel:
        sel.register(pipe, selectors.EVENT_READ)
        buffer = b""
        while sel.select(timeout=5):
            data = os.read(pipe.fileno(), 4096)
            if not data:
                raise RuntimeError("unexpected end of iostat")
            *lines, buffer = (buffer + data).split(b"\n")
            for line in lines:
                fields = line.decode("ascii").split()
                if not fields or fields[0] == "KB/t":
                    continue
                if fields[0].startswith("disk"):
                    if fields != [disk, "cpu", "load", "average"]:
                        raise ValueError("unexpected disk or iostat header")
                    continue
                if len(fields) != 9:
                    raise ValueError("unexpected iostat row")
                mbps = float(fields[2])
                user, system, idle = map(int, fields[3:6])
                if not math.isfinite(mbps) or mbps < 0 or not all(0 <= v <= 100 for v in (user, system, idle)):
                    raise ValueError("invalid iostat counters")
                yield dict(disk_mb_s=mbps, cpu_user=user, cpu_system=system, cpu_idle=idle)
    raise TimeoutError("iostat stopped reporting")


@contextmanager
def process(argv, **kwargs):
    with subprocess.Popen(argv, **kwargs) as proc:
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()


def collect(destination, disk, command):
    if not re.fullmatch(r"disk[0-9]+", disk):
        raise ValueError("use a single whole disk, for example disk0")
    with destination.open("x", encoding="utf-8") as log, process(
        ["/usr/sbin/iostat", "-w", "1", disk], stdout=subprocess.PIPE, env={"LC_ALL": "C"}
    ) as meter:
        events = readings(meter.stdout, disk)
        next(events)  # The first line is the average since boot.
        utc, mono = time.time_ns(), time.monotonic_ns()
        with process(command) as run:
            for row in events:
                end, finish = time.time_ns(), time.monotonic_ns()
                if not 500_000_000 <= finish - mono <= 5_000_000_000 or end <= utc:
                    raise ValueError("iostat clock discontinuity or buffered sample")
                row.update(disk=disk, started_ns=utc, ended_ns=end,
                           monotonic_start_ns=mono, monotonic_end_ns=finish)
                utc, mono = end, finish
                status = run.poll()
                if status is not None:
                    row["exit_code"] = status
                print(json.dumps(row, allow_nan=False), file=log, flush=True)
                if status is not None:
                    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disk", default="disk0")
    parser.add_argument("destination", type=Path)
    parser.add_argument("action", choices=("run", "diagnose"))
    parser.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("macOS iostat required")
    command = [sys.executable, "-B", Path(__file__).with_name("paired24.py"), args.action, *args.args]
    return collect(args.destination, args.disk, command)


if __name__ == "__main__":
    raise SystemExit(main())
