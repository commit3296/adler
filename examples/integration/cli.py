"""Read a base preview or a saved private report using only the standard library."""
import argparse
import json
import os
from pathlib import Path
import subprocess


def counts(obj, *keys):
    values = [obj[key] for key in keys]
    if any(type(n) is not int or n < 0 for n in values):
        raise ValueError("expected unsigned counts")
    return values


def read_preview(raw, top=None):
    view = json.loads(raw)
    if (type(view["schema_version"]) is not int or view["schema_version"] != 2
            or view["catalog"] != "base" or view["lineage"] != "bundled"
            or view["top"] != top or type(view["top"]) is not type(top)):
        raise ValueError("unsupported preview or unexpected scope")
    listed, blocked, ceiling = counts(view, "listed", "policy_blocked", "eligible_ceiling")
    plain, unsupported, both = counts(view, "plaintext_blocked", "unsupported_constraints", "overlap")
    ranked, unranked, above = counts(view, "ranked", "unranked", "above_top")
    gaps = counts(view, "unknown_upstream", "without_non_source_tag", "unknown_validation")
    if (max(gaps) > listed or both > min(plain, unsupported) or plain + unsupported - both != blocked
            or blocked + ceiling != listed
            or (top is None and (above or listed != ranked + unranked))
            or (top is not None and listed + above != ranked)):
        raise ValueError("inconsistent preview counts")
    if ranked + unranked == 0:
        state = "empty"
    elif not listed:
        state = "rank_empty"
    elif not ceiling:
        state = "all_blocked"
    else:
        state = "partial" if blocked else "unblocked"
    if view["state"] != state:
        raise ValueError("inconsistent preview state")
    return view


def preview(top=None):
    command = [os.environ.get("ADLER_BIN", "adler"), "--no-wmn", "--coverage", "--format", "json"]
    if top is not None:
        command.extend(["--top", str(top)])
    # Coverage only succeeds on exit 0. Never strip logs from stdout.
    result = subprocess.run(command, stdout=subprocess.PIPE, check=True, timeout=30)
    return read_preview(result.stdout, top)


def read_report(raw):
    report = json.loads(raw)
    if type(report["schema_version"]) is not int or report["schema_version"] != 6:
        raise ValueError("unsupported private report")
    # Execution counts distinct sites. Summary counts rows, including duplicates.
    run = report["execution"]
    selected, done, unresolved, cancelled, missing = counts(
        run, "selected", "completed", "unresolved", "cancelled", "unreturned")
    if done + unresolved + cancelled + missing != selected:
        raise ValueError("inconsistent execution counts")
    status = run["status"]
    if status not in ("finished", "interrupted", "incomplete", "running"):
        raise ValueError("unknown phase")
    if status == "finished" and (cancelled or missing):
        raise ValueError("finished report with missing work")
    total, found, negative, uncertain = counts(report["summary"], "total", "found", "not_found", "uncertain")
    if total != found + negative + uncertain:
        raise ValueError("inconsistent row counts")
    return dict(status=status, negative_rows=negative, unresolved_sites=unresolved,
                unreturned_sites=missing, cancelled_sites=cancelled)


def scan_rows(lines):
    """Read scan NDJSON frames. Even clean EOF cannot prove scope completion."""
    for line in lines:
        if not line.endswith(b"\n"):
            raise ValueError("truncated frame")
        row = json.loads(line)
        if not isinstance(row, dict) or not isinstance(row.get("site"), str) or row.get("kind") not in (
            "found", "not_found", "uncertain"
        ):
            raise ValueError("unexpected scan frame")
        yield row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--top", type=int)
    mode.add_argument("--report", type=Path)
    args = parser.parse_args()
    try:
        output = read_report(args.report.read_bytes()) if args.report else preview(args.top)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        parser.exit(2, "Unable to read a supported Adler result.\n")
    print(json.dumps(output))
