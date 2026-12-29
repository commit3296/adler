"""Generate the v0.22 aggregate report from reviewed local evidence."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
import tomllib

import catalog11
import outcomes11
from compare import ROOT

TAG = "v0.22.0"
REVIEWED = "2026-12-29"
REVISION = "794eab9dea7a09a27ac100b33a6cc6650473c5b3"
PREVIEW = ROOT / "docs/evidence" / TAG / (TAG + "-preview.json")
PREVIEW_SHA256 = "b98ddc78661d50ffbaf8585735456ac12fa633f4ed3f226679d83347b5ba5f5e"
TOOLS = dict(python="3.14.6", rustc="1.98.1", node="24.21.0", npm="11.19.0")
SUITES = dict(registry="registry-membership-v2", validation="dated-rule-evidence-v2",
              backlog="metadata-review-v1", scope="catalog-scope-v1",
              regressions="stage10-historical-v1", outcomes="stage10-synthetic-v1")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def render(report):
    return (json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()


def signed(body):
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return dict(body, receipt=sha256(raw).hexdigest())


def count(n):
    return type(n) is int and 0 <= n < 2**53


def label(value):
    return isinstance(value, str) and value.strip() and value.isprintable()


def section(name, data):
    fields = {"title", "suite", "denominator", "unit", "metrics", "notes", "sources"}
    require(set(data) in (fields, fields | {"fixture_sha256"}) and data["suite"] == SUITES[name],
            f"{name}: unexpected fields or suite")
    require(count(data["denominator"]) and data["denominator"] and label(data["title"])
            and label(data["unit"]), f"{name}: invalid population")
    require(isinstance(data["notes"], list) and data["notes"] and all(map(label, data["notes"])),
            f"{name}: missing limitation")
    require(isinstance(data["metrics"], dict) and data["metrics"], f"{name}: no metrics")
    for key, metric in data["metrics"].items():
        require(re.fullmatch("[a-z][a-z0-9_]*", key) and set(metric) == {"label", "value", "unit"}
                and label(metric["label"]) and label(metric["unit"])
                and (metric["value"] is None or count(metric["value"])), f"{name}: bad metric {key}")
    if "fixture_sha256" in data:
        require(re.fullmatch("[a-f0-9]{64}", data["fixture_sha256"]), f"{name}: invalid fixture")
    files = data["sources"]
    require(isinstance(files, list) and files and len(set(files)) == len(files),
            f"{name}: missing or repeated evidence")
    sources = {}
    for path in sorted(files):
        source = (ROOT / path).resolve()
        require(source.is_relative_to(ROOT) and source.relative_to(ROOT).as_posix() == path,
                "noncanonical source")
        sources[path] = sha256(source.read_bytes()).hexdigest()
    return signed(dict(tag=TAG, **{**data, "sources": sources}))


def build():
    raw = {**catalog11.sections(), **outcomes11.sections()}
    require(raw.keys() == SUITES.keys(), "unexpected section set")
    return signed(dict(schema_version=2, tag=TAG, status="preview", revision=REVISION,
                       reviewed_at=REVIEWED, generator="quality11-v1", tools=TOOLS,
                       sections={name: section(name, raw[name]) for name in SUITES}))


def verify(report, archived):
    # The pinned bytes bind each label, unit, null, population, source hash and receipt.
    require(sha256(archived).hexdigest() == PREVIEW_SHA256, "unreviewed preview archive")
    require(render(report) == archived, "stale aggregate or changed inputs")


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def verify_tools():
    actual = dict(python=platform.python_version(), rustc=command("rustc", "-V").split()[1],
                  node=command("node", "-v").removeprefix("v"), npm=command("npm", "-v"))
    require(actual == TOOLS, f"reference toolchain mismatch: {actual}")


def release(preview):
    version = tomllib.loads((ROOT / "Cargo.toml").read_text(encoding="utf-8"))["workspace"]["package"]["version"]
    require("v" + version == TAG, "workspace version differs")
    revision = command("git", "rev-parse", "HEAD")
    require(command("git", "rev-parse", "--verify", f"refs/tags/{TAG}^{{commit}}") == revision
            and not command("git", "status", "--porcelain"), "expected a clean tagged checkout")
    body = {k: v for k, v in preview.items() if k != "receipt"}
    return signed(dict(body, status="release", revision=revision))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--preview", action="store_true")
    modes.add_argument("--release", action="store_true")
    parser.add_argument("--verify-tools", action="store_true", help="require the reference toolchain")
    args = parser.parse_args()
    if args.verify_tools:
        verify_tools()
    report = build()
    verify(report, PREVIEW.read_bytes())
    if args.check:
        print(PREVIEW_SHA256)
    else:
        sys.stdout.buffer.write(render(release(report) if args.release else report))


if __name__ == "__main__":
    main()
