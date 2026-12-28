"""Run paired synthetic index trials on Unix. Write CSV to standard output."""

import argparse
import os
import subprocess
import sys


def measure(binary, files, rows, variant, operation, samples):
    cmd = [binary, str(files), str(rows), variant, operation, str(samples)]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as proc:
        result = proc.stdout.read().strip()
        _, status, usage = os.wait4(proc.pid, 0)
        proc.returncode = os.waitstatus_to_exitcode(status)
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode, cmd)
    rss = usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    return f"{result},{rss}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--wide", action="store_true", help="only 2,205-row stress data")
    parser.add_argument("--samples", type=int, default=41)
    parser.add_argument("--smoke", action="store_true",
                        help="single filter pair per size with one timed sample")
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("positive sample count required")
    sizes = [(n, 2205) for n in (200, 201)] if args.wide else [
        (n, rows) for rows in (1, 32) for n in (200, 500, 1, 50, 201)
    ]
    print("operation,files,rows,pair,variant,samples,import_us,index_bytes,"
          "source_bytes,first_us,p50_us,p95_us,peak_rss_bytes", flush=True)
    if args.smoke:
        args.samples = 1
    for operation in (["filter"] if args.smoke else ["filter", "list", "get"]):
        for files, rows in sizes:
            for pair in range(1, 2 if args.smoke else 4):
                order = ["json", "sqlite"] if pair != 2 else ["sqlite", "json"]
                for variant in order:
                    result = measure(args.binary, files, rows, variant, operation, args.samples)
                    print(f"{operation},{files},{rows},{pair},{variant},{args.samples},{result}",
                          flush=True)


if __name__ == "__main__":
    main()
