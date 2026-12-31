"""Shared settings for the two full MCP smoke probes."""
from __future__ import annotations

import argparse
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory


@dataclass
class Probe:
    live: bool
    scans: str
    env: dict[str, str]


@contextmanager
def isolated_probe(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(
        description="Check a local Adler MCP server using temporary history.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--live", action="store_true",
        help="Also run doctor_check and scan_username against external sites. "
             "ADLER_MCP_SKIP_LIVE=1 disables these checks even with --live.",
    )
    args = parser.parse_args(argv)
    skip = os.environ.get("ADLER_MCP_SKIP_LIVE", "").strip().lower() in ("1", "true", "yes")
    if args.live and skip:
        print("ADLER_MCP_SKIP_LIVE overrides --live")
    with TemporaryDirectory(prefix="adler-probe-") as home:
        root = Path(home)
        scans = root / "scans"
        scans.mkdir()
        env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=str(root / "config"),
                   XDG_CACHE_HOME=str(root / "cache"))
        env.pop("ADLER_WATCHLIST", None)
        yield Probe(args.live and not skip, str(scans), env)
