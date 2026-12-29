"""Verify the stage 09 approval without consuming the comparison."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os

from compare import unique_keys
from freeze22 import EVIDENCE, build

REVIEW_LOCK = "df90ab73d1f32edb9dd7e54eeda0a9f050baeccac3dd2d44184303a31cfadef0"
UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def timestamp(value):
    instant = datetime.strptime(value, UTC_FORMAT).replace(tzinfo=timezone.utc)
    if instant.strftime(UTC_FORMAT) != value or instant > datetime.now(timezone.utc):
        raise ValueError("invalid UTC timestamp")
    return instant


def approval(root, freeze, lock):
    raw = (root / "freeze.json").read_bytes()
    if raw != (json.dumps(freeze, sort_keys=True, indent=2, allow_nan=False) + "\n").encode():
        raise ValueError("freeze no longer matches generated inputs")
    ledger = (root / "disagreements.json").read_bytes()
    issues = json.loads(ledger, object_pairs_hook=unique_keys)
    if not isinstance(issues, list) or any(
            not isinstance(row, dict) or set(row) != {"topic", "resolution", "status"}
            or row["status"] != "resolved"
            or not all(isinstance(v, str) and v.strip() for v in row.values())
            for row in issues):
        raise ValueError("unresolved disagreement")
    signed = (root / "review.json").read_bytes()
    record = json.loads(signed, object_pairs_hook=unique_keys)
    binding = dict(freeze_sha256=sha256(raw).hexdigest(),
                   disagreements_sha256=sha256(ledger).hexdigest())
    if (set(record) != {*binding, "reviewer", "reviewed_at", "decision", "scope"}
            or any(record[k] != v for k, v in binding.items())
            or record["decision"] != "approved" or record["reviewer"] != "Codex review09"
            or record["reviewer"] == freeze["prepared_by"]
            or not isinstance(record["scope"], str) or not record["scope"].strip()
            or sha256(signed).hexdigest() != lock):
        raise ValueError("invalid independent approval")
    timestamp(record["reviewed_at"])
    return dict(freeze_sha256=binding["freeze_sha256"], review_sha256=lock,
                reviewed_at=record["reviewed_at"])


def usage(root, binding):
    path = root / "first-use.json"
    if not path.exists() and not path.is_symlink():
        return dict(status="frozen_unscored", first_used_at=None)
    record = json.loads(path.read_bytes(), object_pairs_hook=unique_keys)
    if (set(record) != {*binding, "first_used_at"}
            or any(record[k] != v for k, v in binding.items())
            or timestamp(record["first_used_at"]) < timestamp(binding["reviewed_at"])):
        raise ValueError("invalid first-use receipt")
    return dict(status="regression_only", first_used_at=record["first_used_at"])


def record_use(root, binding):
    now = datetime.now(timezone.utc).strftime(UTC_FORMAT)
    if timestamp(now) < timestamp(binding["reviewed_at"]):
        raise ValueError("first use precedes review")
    with (root / "first-use.json").open("xb") as stream:
        stream.write((json.dumps(dict(binding, first_used_at=now), sort_keys=True, indent=2)
                      + "\n").encode())
        stream.flush()
        os.fsync(stream.fileno())


def begin_first_use():
    """Stage 10 only. Consume before exposing inputs, even if scoring later fails."""
    freeze, batches = build()
    record_use(EVIDENCE, approval(EVIDENCE, freeze, REVIEW_LOCK))
    return batches


def check():
    freeze, _ = build()
    binding = approval(EVIDENCE, freeze, REVIEW_LOCK)
    return dict(**binding, **usage(EVIDENCE, binding), **freeze["independent_checks"],
                unseen_claim_allowed=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    print(json.dumps(check(), indent=2, sort_keys=True))
