"""Render the frozen Actions and Pages timeline offline with Python 3.11+."""
from collections import Counter
from datetime import datetime
from pathlib import Path
import json
from statistics import median


def seconds(start, end):
    duration = datetime.fromisoformat(end) - datetime.fromisoformat(start)
    if duration.total_seconds() < 0:
        raise ValueError("reversed timestamps")
    return int(duration.total_seconds())


def elapsed(run):
    return seconds(run["created_at"], run["updated_at"])


def clock(value):
    minutes, remainder = divmod(value, 60)
    return f"{int(minutes)}:{remainder:04.1f}" if remainder % 1 else f"{int(minutes)}:{remainder:02.0f}"


def link(run):
    return f"[{clock(elapsed(run))}](https://github.com/commit3296/adler/actions/runs/{run['id']})"


def render(data):
    print("# Release timeline · 2026-12-31 UTC\n")
    print("Times are minutes and seconds. Workflow intervals include queues and retries.")
    print("Pages links identify the stable documentation commit. Independent installation")
    print("and final smoke completion were not timestamped consistently.\n")
    print("| Version | Main CI | Publish workflow | Archive workflow | Archive attempts | Pages ready (UTC) | Publish start to last workflow or Pages | Main CI start to same point |")
    print("|---|---:|---:|---:|---:|---|---:|---:|")
    durations = []
    for row in data["stable"]:
        ci, pub, archive, pages = (row[key] for key in ("ci", "publish", "assets", "pages"))
        if any(r["conclusion"] != "success" for r in (ci, pub, archive, pages)):
            raise ValueError("incomplete stable timeline")
        end = max(ci["updated_at"], pub["updated_at"], archive["updated_at"], pages["completed_at"])
        full = seconds(ci["created_at"], end)
        durations.append(full)
        docs = f"[{pages['completed_at']}](https://github.com/commit3296/adler-docs/commit/{pages['head_sha']})"
        print(f"| {row['tag']} | {link(ci)} | {link(pub)} | {link(archive)} | {archive['run_attempt']} | {docs} | {clock(seconds(pub['created_at'], end))} | {clock(full)} |")
    print(f"\nMedian observed main interval across {len(durations)} versions is **{clock(median(durations))}**.")
    runs = data["manual_archive_runs"]
    counts = Counter(run["conclusion"] for run in runs)
    successful = [elapsed(run) for run in runs if run["conclusion"] == "success"]
    print(f"\nOf {len(runs)} manual archive runs, {len(successful)} succeeded, {counts['failure']} failed and {counts['cancelled']} were cancelled.")
    print(f"Successful runs ranged from {clock(min(successful))} to {clock(max(successful))} with a median of {clock(median(successful))}.")
    print("These dispatches include different revisions, retries and test scenarios.\n")
    print("| RC telemetry | Sampled interval (s) | Misses out of 60 |\n|---|---:|---:|")
    for rc in data["rc"]:
        print(f"| {rc['id']} | {(rc['end_ns'] - rc['start_ns']) / 1e9:.3f} | {rc['misses']} |")
    jobs = data["unassigned_macos_21"]
    if any(j["runner"] or j["steps"] or j["conclusion"] != "cancelled" for j in jobs):
        raise ValueError("unexpected job activity")
    print("\nv0.21.0 cancelled jobs with no assigned runner or executed steps\n")
    for target, count in sorted(Counter(j["target"] for j in jobs).items()):
        print(f"- {target} × {count}")


if __name__ == "__main__":
    render(json.loads(Path(__file__).with_name("timeline.json").read_bytes()))
