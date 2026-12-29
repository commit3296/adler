"""Single-custodian, offline stewardship of the stage 09 private panel.

Use a dedicated owner-only directory on private storage outside Git. A steward
must verify consent, independent evidence, and sanitization before handing over
bytes. Hashes bind the reviewed materials, they cannot verify permission.
Dates are UTC days. The deletion deadline is exclusive. Keep per-case review
derivatives only in the managed reviews directory under the same opaque ID.
"""
from collections import Counter
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile

import baseline23
from compare import ROOT, unique_keys

START, END = "2027-01-01", "2027-03-31"
TOKEN = re.compile("[a-f0-9]{64}")
SITE = re.compile("(base|wmn)-[a-f0-9]{24}")
BINDING = ("site", "revision", "contributor", "snapshot_date", "snapshot_sha256")
PROOFS = ("authorization_sha256", "withdrawal_sha256", "evidence_sha256")
FLAGS = ("voluntary", "offline_evaluation", "independent_evidence", "sanitized")
FIELDS = set(BINDING + PROOFS + FLAGS + ("role", "consent_date", "evidence_date",
                                        "delete_on", "sanitization"))
REASONS = ("permission", "evidence", "sanitization", "altered", "timing", "retention", "binding")


def _day(value):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("expected an ISO day") from None
    if day.isoformat() != value:
        raise ValueError("expected an ISO day")
    return value


def _token(value):
    return isinstance(value, str) and TOKEN.fullmatch(value) is not None


def _reject(p, offered):
    if not isinstance(p, dict) or p.keys() != FIELDS:
        return "permission"
    if (p["role"] not in ("owner", "partner") or p["voluntary"] is not True
            or p["offline_evaluation"] is not True or not _token(p["authorization_sha256"])
            or not _token(p["withdrawal_sha256"])):
        return "permission"
    if p["independent_evidence"] is not True or not _token(p["evidence_sha256"]):
        return "evidence"
    if p["sanitized"] is not True or p["sanitization"] != "unchanged":
        return "altered" if p["sanitization"] == "affected" else "sanitization"
    if (not isinstance(p["site"], str) or not SITE.fullmatch(p["site"])
            or not all(_token(p[key]) for key in ("revision", "contributor", "snapshot_sha256"))):
        return "binding"
    try:
        if not (START <= _day(p["snapshot_date"]) == _day(p["evidence_date"]) <= offered <= END
                and _day(p["consent_date"]) <= offered):
            return "timing"
        if _day(p["delete_on"]) <= offered:
            return "retention"
    except ValueError:
        return "timing"
    return None


def _inspect(records, as_of):
    _day(as_of)
    seen, eligible, statuses, reasons = set(), {}, Counter(), Counter()
    for record in records:
        key, state = record["id"], record["state"]
        if not _token(key) or key in seen or _day(record["offered_on"]) > as_of:
            raise ValueError("invalid offer identity or date")
        seen.add(key)
        fields = {"id", "state", "offered_on"}
        if state == "accepted":
            fields.add("permission")
            permission = record["permission"]
            if _reject(permission, record["offered_on"]) or permission["delete_on"] <= as_of:
                raise ValueError("invalid or expired permission, purge before use")
            eligible[key] = {field: permission[field] for field in BINDING}
        elif state == "rejected" and record["reason"] in REASONS:
            fields.add("reason")
            reasons[record["reason"]] += 1
        elif state in ("withdrawn", "expired") and record["offered_on"] <= _day(record["closed_on"]) <= as_of:
            fields.add("closed_on")
            reasons[state] += 1
        else:
            raise ValueError("invalid intake state")
        if record.keys() != fields:
            raise ValueError("unexpected private record fields")
        statuses[state] += 1
    counts = dict(offered=len(seen), accepted=len(seen) - statuses["rejected"],
                  withdrawn=statuses["withdrawn"], expired=statuses["expired"],
                  excluded=statuses["expired"] + statuses["rejected"],
                  active=len(eligible), reasons=dict(reasons))
    return eligible, counts


def active(records, as_of):
    """Private joins only. Never publish case bindings."""
    return _inspect(records, as_of)[0]


def summary(records, as_of):
    """Raw totals for subsequent small-cell suppression."""
    return _inspect(records, as_of)[1]


def _private(path):
    if (path.is_symlink() or not path.is_dir() or path.stat().st_uid != os.getuid()
            or path.stat().st_mode & 0o077):
        raise ValueError("expected a private owner-only directory")


def _bytes(path):
    if (path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1
            or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077):
        raise ValueError("invalid private artifact")
    return path.read_bytes()


class Vault:
    """One trusted writer. No network, database or enrollment automation."""

    def __init__(self, root):
        root = Path(root)
        _private(root)
        root = root.resolve()
        if root.is_relative_to(ROOT) or any((p / ".git").exists() for p in (root, *root.parents)):
            raise ValueError("keep private artifacts out of Git")
        self.ledger, self.snapshots, self.reviews = (root / d for d in ("permissions", "snapshots", "reviews"))
        for folder in (self.ledger, self.snapshots, self.reviews):
            folder.mkdir(mode=0o700, exist_ok=True)
            _private(folder)

    def _check_storage(self):
        for path in (self.ledger.parent, self.ledger, self.snapshots, self.reviews):
            _private(path)

    def _write(self, record):
        with tempfile.TemporaryDirectory(dir=self.ledger.parent) as tmp:
            path = Path(tmp) / "pending"
            with open(path, "xb", opener=_opener) as stream:
                stream.write(json.dumps(record, sort_keys=True).encode())
            os.replace(path, self.ledger / record["id"])

    def _load(self, key):
        self._check_storage()
        if not _token(key):
            raise ValueError("expected opaque ID")
        row = json.loads(_bytes(self.ledger / key), object_pairs_hook=unique_keys)
        if not isinstance(row, dict) or row.get("id") != key:
            raise ValueError("mismatched case ID")
        # Validate at admission/closure before acting on a persisted state.
        _inspect([row], row.get("closed_on", row.get("offered_on")))
        return row

    def offer(self, key, permission, snapshot, as_of):
        self._check_storage()
        if not _token(key) or any(os.path.lexists(folder / key)
                                  for folder in (self.ledger, self.snapshots, self.reviews)):
            raise ValueError("invalid or repeated ID")
        reason = _reject(permission, _day(as_of))
        if not reason and (not isinstance(snapshot, bytes) or not snapshot
                           or sha256(snapshot).hexdigest() != permission["snapshot_sha256"]
                           or baseline23.baseline_population().get(permission["site"]) != permission["revision"]):
            reason = "binding"
        row = dict(id=key, offered_on=as_of)
        if reason:
            self._write(dict(row, state="rejected", reason=reason))
            return reason
        # Persist permission first. A failed snapshot write leaves a blocked
        # case that can still be withdrawn, never an untracked snapshot.
        self._write(dict(row, state="accepted", permission=permission))
        with open(self.snapshots / key, "xb", opener=_opener) as stream:
            stream.write(snapshot)
        return None

    def _purge(self, row, as_of, state):
        if row["state"] == "accepted":
            self._write(dict(id=row["id"], offered_on=row["offered_on"], state=state, closed_on=as_of))
        # A failed deletion leaves the case inaccessible. Retry on every sweep.
        for folder in (self.snapshots, self.reviews):
            (folder / row["id"]).unlink(missing_ok=True)

    def withdraw(self, key, as_of):
        row = self._load(key)
        if _day(as_of) < row["offered_on"] or row["state"] not in ("accepted", "withdrawn"):
            raise ValueError("invalid withdrawal")
        self._purge(row, as_of, "withdrawn")

    def expire(self, as_of):
        self._check_storage()
        _day(as_of)
        for path in self.ledger.iterdir():
            row = self._load(path.name)
            if row["state"] != "accepted" or _day(row["permission"]["delete_on"]) <= as_of:
                self._purge(row, as_of, "expired")

    def records(self, as_of):
        self.expire(as_of)
        rows = [self._load(path.name) for path in sorted(self.ledger.iterdir())]
        for key, entry in active(rows, as_of).items():
            self._verify(key, entry)
        return rows

    def _verify(self, key, entry):
        data = _bytes(self.snapshots / key)
        if sha256(data).hexdigest() != entry["snapshot_sha256"]:
            raise ValueError("snapshot digest mismatch")
        return data

    def read(self, key, as_of):
        row = self._load(key)
        if row["state"] == "accepted" and _day(row["permission"]["delete_on"]) <= _day(as_of):
            self._purge(row, as_of, "expired")
            raise ValueError("expired permission")
        entry = active([row], as_of).get(key)
        if entry is None:
            raise ValueError("inactive permission")
        return self._verify(key, entry)


def _opener(path, flags):
    return os.open(path, flags, 0o600)
