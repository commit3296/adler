"""Intel trial only. Time workspace rustc calls and the final cc subprocess."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time


def timed(command, name, **settings):
    start = time.monotonic_ns()
    # Cargo's inherited jobserver descriptors coordinate LLVM and Cargo work.
    status = subprocess.call(command, close_fds=False)
    if not status:
        elapsed = time.monotonic_ns() - start
        destination = Path(os.environ["ADLER_TIMER_DIR"]) / (name + ".json")
        with destination.open("x", encoding="utf-8") as stream:
            json.dump(dict(ns=elapsed, **settings), stream)
    return status


def main(args):
    if Path(sys.argv[0]).name == "cc":
        return timed(["/usr/bin/cc", *args], "link")

    if "--crate-name" not in args or "--target" not in args or "--crate-type" not in args:
        os.execvp(args[0], args)
    name = args[args.index("--crate-name") + 1]
    if name not in ("adler", "adler_server", "adler_core", "adler_mcp"):
        os.execvp(args[0], args)
    if name == "adler":
        args.extend(["-C", "linker=" + os.environ["ADLER_TIMER_LINKER"]])
    flags = [args[i + 1] if arg == "-C" else arg[2:]
             for i, arg in enumerate(args) if arg.startswith("-C")]
    return timed(args, name, flags=[f for f in flags if f.startswith(("codegen-units=", "lto="))])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
