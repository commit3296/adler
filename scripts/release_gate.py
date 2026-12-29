"""Permit a stable release only on an explicit dispatch for the current main SHA."""

import os
from pathlib import Path
import re
import subprocess
import tomllib

MAIN = "refs/heads/main"
SHA = re.compile(r"[0-9a-f]{40}")
STABLE = re.compile(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")


def git(*args):
    return subprocess.check_output(["git", *args], text=True, timeout=60).strip()


def should_publish(event, ref, trigger, reviewed):
    if event == "push":
        return False
    if event != "workflow_dispatch" or ref != MAIN:
        raise ValueError("publication requires manual dispatch on main")
    if not SHA.fullmatch(reviewed) or reviewed != trigger or git("rev-parse", "HEAD") != reviewed:
        raise ValueError("reviewed SHA, event and checkout must match exactly")

    with Path("Cargo.toml").open("rb") as manifest:
        version = tomllib.load(manifest)["workspace"]["package"]["version"]
    if not STABLE.fullmatch(version):
        raise ValueError("publication requires a stable workspace version")

    # Packaging generates ignored web assets. Tracked source must still
    # be byte-for-byte the reviewed tree when the release command starts.
    git("diff", "--quiet", "--no-ext-diff", "HEAD", "--")
    tag = "refs/tags/v" + version
    peeled = tag + "^{}"
    # One remote view, including the commit behind an annotated tag. A
    # queued dispatch must see tags created by the preceding release job.
    refs = {}
    for line in git("ls-remote", "origin", MAIN, tag, peeled).splitlines():
        sha, name = line.split("\t")
        if not SHA.fullmatch(sha) or name in refs or name not in (MAIN, tag, peeled):
            raise ValueError("invalid remote ref listing")
        refs[name] = sha
    if refs.get(MAIN) != reviewed:
        raise ValueError("main moved since review")
    if tag in refs or peeled in refs:
        if tag not in refs or refs.get(peeled, refs[tag]) != reviewed:
            raise ValueError("version tag conflicts with reviewed SHA")
        print(f"v{version} already tagged at the approved revision, skipping duplicate")
        return False
    # No persistent attempt flag. Before the CLI creates its tag, a failed
    # partial publish can be retried at this same SHA via release-plz.
    return True


if __name__ == "__main__":
    publish = should_publish(os.environ["GITHUB_EVENT_NAME"], os.environ["GITHUB_REF"],
                             os.environ["GITHUB_SHA"], os.environ.get("EXPECTED_SHA", ""))
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"publish={str(publish).lower()}", file=output)
