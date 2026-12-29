"""Replay the current Rust decision code on offline fixtures, without scoring it."""
import secrets
import subprocess

import controls23
import historical22
import replay22
import snapshot
from compare import ROOT

BRIDGE_SHA256 = "be5cab0039b6bd834656f5b2325eb48faba832c5795287942b23d6bcdb1c4479"


def preflight():
    """Pin the observation adapters, leaving the decision code free to change."""
    contract = historical22.vote_contract()
    if snapshot.digest(ROOT / snapshot.SUITE) != contract["suite_sha256"]:
        raise ValueError("historical vote inputs changed")
    if snapshot.digest(ROOT / replay22.BRIDGE) != BRIDGE_SHA256:
        raise ValueError("observation bridge changed")
    return dict(votes_sha256=contract["suite_sha256"], bridge_sha256=BRIDGE_SHA256)


def votes():
    """Return all twelve legacy rows. Policy groups identical inputs before scoring."""
    preflight()
    contract = historical22.vote_contract()
    stdout = subprocess.check_output(
        ["cargo", "test", "--offline", "--locked", "-p", "adler-core", "--lib",
         "synthetic_quality::synthetic_vote_report", "--", "--exact", "--nocapture",
         "--format=terse"], cwd=ROOT, text=True, timeout=600)
    baseline = contract["synthetic"], contract["cases"]
    return historical22.vote_rows(contract, baseline, snapshot.parse_report(stdout))


def controls(rows):
    """Only literal payloads and fresh opaque request IDs cross the Rust boundary."""
    preflight()
    controls23.preflight(rows)
    batch = replay22.requests(rows)
    # A prior run's replies must fail even when the payloads are identical.
    owners = {}
    for request in batch:
        token = secrets.token_hex(32)
        owners[token] = request["id"]
        request["id"] = token
    secrets.SystemRandom().shuffle(batch)
    # The original bridge joins by ID and SHA-256, rejecting duplicates and omissions.
    replies = replay22.release_controls(ROOT, batch)
    result = {}
    for token, reply in replies.items():
        if (set(reply) != {"id", "sha256", "outcome"}
                or reply["outcome"] not in ("found", "not_found", "uncertain")):
            raise ValueError("invalid control outcome")
        result[owners[token]] = reply["outcome"]
    return result
