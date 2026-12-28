"""Replay one synthetic saved scan at a time through the private CLI reader.

The observer has no access to expected decisions or reference classes.
It returns one observation per eligible case, even on failed execution.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from compare import finite_float, unique_keys

KINDS = ("found", "not_found", "uncertain")


def _result(outcome, reason=None, stage=None, **details):
    return dict(outcome=outcome, reason=reason, stage=stage, **details)


def _reason(row):
    # Do not put free-text error details into a public measurement.
    reason = row.get("reason")
    if reason is None:
        return "missing_reason"
    if isinstance(reason, dict) and len(reason) == 1:
        reason, detail = next(iter(reason.items()))
        if not isinstance(detail, str):
            raise ValueError("invalid reason details")
    if not isinstance(reason, str) or not re.fullmatch("[a-z][a-z0-9_]*", reason):
        raise ValueError("invalid reason tag")
    return reason


def _decision(report, fixture):
    if report["schema_version"] != 5 or report["username"] != fixture["username"]:
        raise ValueError("wrong report")
    summary = report["summary"]
    counts = [summary[kind] for kind in KINDS]
    total = summary["total"]
    if any(type(n) is not int or n < 0 for n in [*counts, total]) or total != sum(counts):
        raise ValueError("invalid summary")
    if total != len(fixture["outcomes"]):
        raise ValueError("incomplete projection")
    if total == 0:
        return _result("missing", "empty_projection", "projection")
    identities = {(row["site"], row["url"]) for row in fixture["outcomes"]}
    for kind in ("found", "uncertain"):
        rows = report.get(kind + "_accounts", [])
        if not isinstance(rows, list) or len(rows) != summary[kind]:
            raise ValueError("inconsistent accounts")
        if any((row["site"], row["url"]) not in identities for row in rows):
            raise ValueError("unrelated report row")

    # Count a duplicated verdict once. Preserve mixed output as a distinct
    # defect so an old CLI cannot receive credit for a clean abstention.
    active = [kind for kind in KINDS if summary[kind]]
    if len(active) > 1:
        return _result("uncertain", "mixed_rows", mixed_counts=dict(zip(KINDS, counts, strict=True)))
    if active[0] == "uncertain":
        reasons = {_reason(row) for row in report["uncertain_accounts"]}
        return _result("uncertain", next(iter(reasons)) if len(reasons) == 1 else "mixed_reasons")
    return _result(active[0])


def _run(binary, fixture, payload, root):
    scan_id = fixture["scan_id"]
    history = root / "history"
    history.mkdir()
    source = history / (scan_id + ".json")
    source.write_bytes(payload)
    env = dict(HOME=str(root), XDG_CONFIG_HOME=str(root), XDG_CACHE_HOME=str(root),
               PATH=os.defpath, USERPROFILE=str(root), APPDATA=str(root), LOCALAPPDATA=str(root))
    if "SystemRoot" in os.environ:
        env["SystemRoot"] = os.environ["SystemRoot"]
    try:
        run = subprocess.run(
            [binary, "--scans-dir", history, "--report-scan", scan_id, "--report-format", "json"],
            cwd=root, env=env, capture_output=True, timeout=20, stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return _result("failed", "timeout", "execution")
    except OSError:
        return _result("failed", "launch_error", "execution")
    finally:
        if (history.is_symlink() or not history.is_dir() or list(history.iterdir()) != [source]
                or source.is_symlink() or not source.is_file() or source.read_bytes() != payload):
            raise OSError("fixture changed")
    if run.returncode:
        return _result("failed", "nonzero_exit", "execution")
    if not run.stdout.strip():
        return _result("missing", "empty_output", "execution")
    try:
        report = json.loads(run.stdout, object_pairs_hook=unique_keys,
                            parse_constant=finite_float, parse_float=finite_float)
    except (ValueError, RecursionError):
        return _result("failed", "invalid_json", "decode")
    try:
        return _decision(report, fixture)
    except (KeyError, TypeError, ValueError):
        return _result("failed", "invalid_report", "projection")


def observe(binary: Path, cases: list[dict]) -> list[dict]:
    """Validate all input bindings before launching any isolated readers."""
    binary = binary.resolve()
    ids, inputs = set(), []
    for case in cases:
        key = case["id"]
        if not isinstance(key, str) or not key.strip() or key in ids:
            raise ValueError("missing or duplicate case ID")
        ids.add(key)
        if case.get("exclusion") is not None:
            continue
        fixture = case["fixture"]
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", fixture["scan_id"]):
            raise ValueError("unsafe scan ID")
        payload = json.dumps(fixture, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        digest = hashlib.sha256(payload).hexdigest()
        if digest != case["fixture_sha256"]:
            raise ValueError("fixture digest mismatch")
        inputs.append((key, digest, fixture, payload))

    observations = []
    for key, digest, fixture, payload in inputs:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                result = _run(binary, fixture, payload, Path(tmp))
        except OSError:
            result = _result("failed", "fixture_io_or_mutation", "source")
        observations.append(dict(id=key, fixture_sha256=digest, **result))
    return observations
