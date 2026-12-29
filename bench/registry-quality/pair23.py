"""Private stage 10 pairing at the decoded response boundary.

A trusted steward supplies the verified artifact pins, a permanent private
ledger directory and the preselected roster. Keep all returned rows private.
The single-use marker deliberately survives errors and build changes.
"""
import os
from pathlib import Path
import re

import blind23
import consent23
import design23
from compare import ROOT
from provenance import digest
from review22 import canonical

BOUNDARY = "decoded_response"
MARKER = "stage10-used.json"
SIDES = {"baseline": "stable_sha256", "candidate": "candidate_sha256"}
OUTCOMES = ("found", "not_found", "uncertain", "failed", "missing")
FIELDS = {"id", "site", "revision", "group", "reference", "snapshot_sha256"}


def roster(records, reviews, *, as_of, prior):
    """Resolve the stage 09 labels against fresh Vault.records before selection."""
    active = consent23.active(records, as_of)
    reviews = list(reviews)
    decisions = blind23.assess(reviews, prior=prior)
    if decisions.keys() != active.keys():
        raise ValueError("inactive or omitted review")
    resolved = []
    for review in reviews:
        key = review["id"]
        if review["split"] != "blind" or any(review[k] != v for k, v in active[key].items()):
            raise ValueError("permission mismatch")
        decision = decisions[key]
        if decision["status"] == "resolved":
            selected = {k: review[k] for k in ("id", "site", "revision", "snapshot_sha256")}
            resolved.append(dict(selected, group=decision["group"], reference=decision["reference"]))
    return design23.select(resolved)


def _hex(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def _prepare(rows, builds):
    pins = {key: builds.get(key) for key in (*SIDES.values(), "adapter_sha256")}
    if not all(map(_hex, pins.values())) or len(set(pins.values())) != len(pins):
        raise ValueError("missing or indistinguishable artifact digests")
    rows = list(rows)
    frame = design23.population() if rows else {}
    indexed = {}
    snapshots, groups, sites = set(), set(), set()
    for row in rows:
        if not isinstance(row, dict) or row.keys() != FIELDS or not all(
                _hex(row[k]) for k in ("id", "group", "revision", "snapshot_sha256")):
            raise ValueError("invalid frozen case")
        site = row["site"]
        if (not isinstance(site, str) or site not in frame or frame[site][0] != row["revision"]
                or row["reference"] not in design23.REFERENCES):
            raise ValueError("invalid site revision or reference")
        if (row["id"] in indexed or row["snapshot_sha256"] in snapshots
                or row["group"] in groups or site in sites):
            raise ValueError("duplicate or unselected case")
        indexed[row["id"]] = dict(row, stratum=frame[site][1])
        snapshots.add(row["snapshot_sha256"])
        groups.add(row["group"])
        sites.add(site)
    return indexed, pins


def _binding(row, pins, side):
    return dict(id=row["id"], revision=row["revision"], snapshot_sha256=row["snapshot_sha256"],
                adapter_sha256=pins["adapter_sha256"], build_sha256=pins[SIDES[side]], boundary=BOUNDARY)


def _answers(indexed, pins, side, replies):
    answers = {}
    for reply in replies:
        key = reply.get("id") if isinstance(reply, dict) else None
        if not isinstance(key, str) or key not in indexed or key in answers:
            raise ValueError("unknown or duplicate reply")
        outcome = reply.get("outcome")
        if outcome not in OUTCOMES or reply != dict(_binding(indexed[key], pins, side), outcome=outcome):
            raise ValueError("unbound or malformed observation")
        answers[key] = outcome
    return answers


def _pairs(indexed, answers):
    return [dict(id=key, site=row["site"], group=row["group"], stratum=row["stratum"],
                 reference=row["reference"],
                 **{side: answers[side].get(key, "missing") for side in SIDES})
            for key, row in sorted(indexed.items())]


def join(roster, baseline, candidate, builds):
    """Validate paired observations, retaining every omission in its denominator."""
    indexed, pins = _prepare(roster, builds)
    answers = {side: _answers(indexed, pins, side, replies)
               for side, replies in (("baseline", baseline), ("candidate", candidate))}
    return _pairs(indexed, answers)


def _consume(directory, indexed, pins):
    path = Path(directory)
    consent23._private(path)
    path = path.resolve()
    if path.is_relative_to(ROOT) or any((p / ".git").exists() for p in (path, *path.parents)):
        raise ValueError("keep the ledger outside Git")
    # One marker for this entire blind partition. Never derive the filename
    # from build hashes or case membership, which can change on retuning.
    marker = dict(consumed=True, boundary=BOUNDARY, pins=pins, roster_sha256=digest(canonical(indexed)))
    try:
        fd = os.open(path / MARKER, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise ValueError("blind partition already consumed") from None
    with os.fdopen(fd, "wb") as stream:
        stream.write(canonical(marker))
        stream.flush()
        os.fsync(stream.fileno())
    directory_fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def once(directory, roster, builds, read, observe):
    """Consume before first read. The trusted observer passes only payload to the runtime."""
    indexed, pins = _prepare(roster, builds)
    if not indexed:
        raise ValueError("cannot consume an empty partition")
    _consume(directory, indexed, pins)
    payloads = {}
    for key, row in sorted(indexed.items()):
        data = read(key)
        if not isinstance(data, bytes) or not data or digest(data) != row["snapshot_sha256"]:
            raise ValueError("changed or absent snapshot")
        payloads[key] = data
    answers = {}
    for side in SIDES:
        batch = [dict(_binding(indexed[key], pins, side), payload=data) for key, data in payloads.items()]
        answers[side] = _answers(indexed, pins, side, observe(side, batch))
    return _pairs(indexed, answers)
