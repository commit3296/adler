"""Verify actual --list-sites output against the tagged catalog. No scans."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import tempfile

from compare import ROOT, unique_keys
from merge_audit import fingerprint
from provenance import DATA, FILES, LEDGERS

BASE = "9c74fe829fe28e458b1ece1ad9bcd42f5d514952"


def tagged(path):
    return subprocess.check_output(["git", "--no-replace-objects", "show", f"{BASE}:{path}"], cwd=ROOT)


def inventory():
    """Review-only stage. Any change to a shipped input requires a separate delta review."""
    records = {}
    for source in FILES:
        documents = []
        for filename in (source, LEDGERS[source]):
            payload = tagged("adler-core/data/" + filename)
            if payload != (DATA / filename).read_bytes():
                raise ValueError(f"unreviewed catalog delta in {filename}")
            documents.append(json.loads(payload, object_pairs_hook=unique_keys))
        for site, row in zip(documents[0]["sites"], documents[1]["rows"], strict=True):
            if site["name"] != row["name"] or row["id"] in records:
                raise ValueError("ambiguous tagged row")
            records[row["id"]] = (row, set(site.get("tags", [])))
    return records


def selections(records):
    active = {k for k, (r, _) in records.items() if r["disposition"] in {"default", "restricted"}}
    visible = {k for k in active if records[k][0]["disposition"] == "default"}
    yield (), visible
    yield ("--nsfw",), active
    yield ("--no-wmn",), {k for k in visible if k.startswith("base-")}
    for tag in sorted(set().union(*(tags for _, tags in records.values()))):
        tagged_ids = {k for k in active if tag in records[k][1]}
        yield ("--tag", tag), tagged_ids if tag == "nsfw" else visible & tagged_ids
        yield ("--exclude-tag", tag), visible - tagged_ids


def verify_listing(result, expected):
    if result.returncode != (0 if expected else 2) or Counter(result.stdout.splitlines()) != Counter(expected):
        raise ValueError("unexpected exit status or filter membership")
    if not expected and "no sites match" not in result.stderr and "no enabled sites match" not in result.stderr:
        raise ValueError("empty listing lacks a filter diagnostic")


def verify(binary, records):
    binary = Path(binary).resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(PATH=os.defpath, HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp)

        def check(case):
            flags, keys = case
            result = subprocess.run([binary, "--list-sites", *flags], text=True, capture_output=True,
                                    stdin=subprocess.DEVNULL, timeout=30, cwd=tmp, env=env)
            try:
                verify_listing(result, [records[key][0]["name"] for key in keys])
            except ValueError as exc:
                raise ValueError(f"failed listing for {flags}") from exc
            return flags, fingerprint(keys)

        with ThreadPoolExecutor(max_workers=3) as pool:
            checked = list(pool.map(check, selections(records)))
    return {"cases": len(checked), "selection_sha256": fingerprint(checked)}
