"""Read-only GitHub telemetry. Reports observed intervals, never release eligibility."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
import re
import subprocess

REPO = "commit3296/adler"
DOCS = REPO + "-docs"
SNAPSHOT = Path(__file__).resolve().parents[1] / "docs/evidence/fast-release/timeline.json"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def utc(value):
    require(isinstance(value, str) and value.endswith("Z"), "missing UTC timestamp")
    return datetime.fromisoformat(value)


def seconds(start, end):
    delta = (utc(end) - utc(start)).total_seconds()
    require(delta >= 0, "reversed interval")
    return delta


def fields(record, *names):
    return {key: record[key] for key in names}


def historical(data):
    """Compact historical proxy only. Archived summaries lack individual attempts."""
    results = []
    for row in data["stable"]:
        ci, pub, archive, pages = [row[k] for k in ("ci", "publish", "assets", "pages")]
        for run in (ci, pub, archive):
            require(run["conclusion"] == "success" and run["run_attempt"] >= 1, "unfinished workflow")
            seconds(run["created_at"], run["updated_at"])
        require(pages["conclusion"] == "success", "unsuccessful Pages")
        finish = max(pages["completed_at"], *(run["updated_at"] for run in (ci, pub, archive)))
        seconds(row["github_published"], pages["completed_at"])
        results.append(dict(schema=1, kind="historical_proxy", version=row["tag"], sha=row["sha"],
                            docs_sha=pages["head_sha"], observed_seconds=seconds(ci["created_at"], finish),
                            after_dispatch_seconds=seconds(pub["created_at"], finish),
                            full_cycle_seconds=None, aggregate_attempts_only=True))
    return results


def api(endpoint):
    return json.loads(subprocess.check_output(["gh", "api", "repos/" + endpoint], timeout=60))


def pages(endpoint, key):
    rows = []
    page = 1
    while True:
        data = api(f"{endpoint}?per_page=100&page={page}")
        rows.extend(data[key])
        if len(rows) == data["total_count"]:
            require(len({x["id"] for x in rows}) == len(rows), "duplicate page entries")
            return rows
        require(data[key] and len(rows) < data["total_count"], "incomplete pagination")
        page += 1


def finished(record, sha):
    require(record["head_sha"] == sha, "mixed revisions")
    require(record["status"] == "completed" and record["conclusion"], "unfinished observation")


def job_record(job, run_id, attempt, sha, prior):
    finished(job, sha)
    require((job["run_id"], job["run_attempt"]) == (run_id, attempt), "wrong job attempt")
    row = fields(job, "id", "name", "created_at", "started_at", "completed_at", "conclusion", "labels")
    # A retry also lists retained jobs with new IDs and the original execution times.
    key = (job["name"], job["started_at"], job["completed_at"], job["conclusion"])
    original = prior.get(key)
    if not job["runner_name"] and not job["steps"] and job["conclusion"] == "cancelled":
        # GitHub can copy the previous cancellation into a later attempt with
        # a fresh start but the original end. Only accept an exact prior end.
        if utc(job["started_at"]) > utc(job["completed_at"]):
            matches = [value for (name, _, end, result), value in prior.items()
                       if (name, end, result) == (job["name"], job["completed_at"], "cancelled")]
            require(len(matches) == 1, "unexplained reversed cancellation")
            original = matches[0]
            row["clock_skew"] = True
    if original is not None:
        row["retained_from_job"] = original
        row["duration_seconds"] = None
        return row
    prior[key] = job["id"]
    if job["conclusion"] == "skipped":
        # GitHub can report completed_at one second before started_at on skipped jobs.
        row["duration_seconds"] = None
        row["clock_skew"] = utc(job["completed_at"]) < utc(job["started_at"])
        return row
    row["duration_seconds"] = seconds(job["started_at"], job["completed_at"])
    row["assigned"] = bool(job["runner_name"])
    row["queue_seconds"] = seconds(job["created_at"], job["started_at"]) if row["assigned"] else None
    row["steps"] = [fields(s, "number", "name", "started_at", "completed_at", "conclusion")
                    for s in job["steps"]]
    for s in row["steps"]:
        if s["conclusion"] != "skipped":
            s["seconds"] = seconds(s["started_at"], s["completed_at"])
    return row


def collect_run(sha, run_id):
    base = f"{REPO}/actions/runs/{run_id}"
    latest = api(base)
    finished(latest, sha)
    require(latest["id"] == run_id and latest["repository"]["full_name"] == REPO, "wrong project")
    run = fields(latest, "id", "event", "path", "head_sha", "created_at", "updated_at",
                 "run_attempt", "conclusion")
    run["seconds"] = seconds(run["created_at"], run["updated_at"])
    run["attempts"] = []
    prior = {}
    for n in range(1, latest["run_attempt"] + 1):
        url = f"{base}/attempts/{n}"
        attempt = api(url) if n < latest["run_attempt"] else latest
        finished(attempt, sha)
        require((attempt["id"], attempt["run_attempt"], attempt["path"]) ==
                (run_id, n, run["path"]), "lost or substituted attempt")
        jobs = pages(url + "/jobs", "jobs")
        a = fields(attempt, "run_attempt", "run_started_at", "updated_at", "conclusion")
        a["seconds"] = seconds(a["run_started_at"], a["updated_at"])
        a["jobs"] = [job_record(j, run_id, n, sha, prior) for j in jobs]
        require(jobs or a["conclusion"] != "success", "missing jobs")
        run["attempts"].append(a)
    artifacts = pages(base + "/artifacts", "artifacts")
    run["artifacts"] = [fields(x, "id", "name", "size_in_bytes", "expired", "created_at") |
                        {"digest": x.get("digest")} for x in artifacts]
    # Reject updates between pagination and reporting, including an in-progress retry.
    keys = ("run_attempt", "updated_at", "conclusion")
    require(fields(api(base), *keys) == fields(latest, *keys), "run changed during collection")
    return run


def collect(sha, ids, docs_sha=None, check_id=None):
    require(re.fullmatch("[a-f0-9]{40}", sha), "expected full commit")
    require(ids and len(set(ids)) == len(ids) and all(i > 0 for i in ids), "invalid run IDs")
    require(bool(docs_sha) == bool(check_id), "supply both documentation pins")
    with ThreadPoolExecutor(max_workers=3) as pool:
        runs = list(pool.map(lambda i: collect_run(sha, i), ids))
    first = min(r["created_at"] for r in runs)
    end = max(r["updated_at"] for r in runs)
    docs = None
    if docs_sha:
        require(re.fullmatch("[a-f0-9]{40}", docs_sha) and check_id > 0, "invalid documentation pins")
        check = api(f"{DOCS}/check-runs/{check_id}")
        finished(check, docs_sha)
        require(check["name"] == "Cloudflare Pages" and check["id"] == check_id, "wrong Pages check")
        docs = fields(check, "id", "head_sha", "started_at", "completed_at", "conclusion")
        docs["seconds"] = seconds(docs["started_at"], docs["completed_at"])
        first = min(first, docs["started_at"])
        end = max(end, docs["completed_at"])
    return dict(schema=1, kind="observations", repository=REPO, sha=sha, runs=runs, pages=docs,
                first=first, last=end, observed_seconds=seconds(first, end), full_cycle_seconds=None)


def observed_cycle(report, markers):
    """Combine operator timestamps with the observed stable workflow boundaries."""
    docs = report["pages"]
    require(docs and docs["conclusion"] == "success", "missing Pages success")
    require(markers["schema"] == 1 and report["sha"] == markers["sha"]
            and docs["head_sha"] == markers["docs_sha"], "wrong marker identity")
    events = markers["events"]
    required = {"merged", "approved", "registry", "signatures", "clean_install", "smoke",
                "public_guide", "quality_data", "fallback"}
    require(set(events) == required and markers["install_method"] in ("source", "archive"),
            "missing or unexpected marker")
    runs = report["runs"]
    by_role = {(r["path"].split("/")[-1], r["event"]): r for r in runs}
    require(len(by_role) == len(runs), "ambiguous workflow role")
    for run in runs:
        require(run["conclusion"] == "success" and run["head_sha"] == report["sha"],
                "unfinished or unrelated workflow")
    publish = by_role[("release-plz.yml", "workflow_dispatch")]
    signed = by_role[("release.yml", "release")]
    for role in (("ci.yml", "push"), ("codeql.yml", "push"), ("release.yml", "workflow_dispatch")):
        seconds(events["merged"], by_role[role]["created_at"])
        seconds(by_role[role]["updated_at"], events["approved"])
    seconds(events["approved"], publish["created_at"])
    seconds(publish["created_at"], signed["created_at"])
    seconds(publish["created_at"], events["registry"])
    seconds(signed["updated_at"], events["signatures"])
    seconds(events["registry"], events["clean_install"])
    seconds(events["signatures"], events["clean_install"])
    seconds(events["clean_install"], events["smoke"])
    for endpoint in ("public_guide", "quality_data", "fallback"):
        seconds(events["smoke"], events[endpoint])
        seconds(docs["completed_at"], events[endpoint])
    last = max([report["last"], *events.values()], key=utc)
    return dict(report, kind="operator_timed", markers=markers, verified_at=last,
                full_cycle_seconds=seconds(events["merged"], last),
                dispatch_to_end_seconds=seconds(publish["created_at"], last))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("historical")
    live = commands.add_parser("collect")
    live.add_argument("sha")
    live.add_argument("runs", nargs="+", type=int)
    live.add_argument("--docs-sha")
    live.add_argument("--pages-id", type=int)
    live.add_argument("--markers", type=Path, help="optional reviewed UTC events for the stable cycle")
    args = parser.parse_args()
    result = (historical(json.loads(SNAPSHOT.read_bytes())) if args.action == "historical"
              else collect(args.sha, args.runs, args.docs_sha, args.pages_id))
    if args.action == "collect" and args.markers:
        result = observed_cycle(result, json.loads(args.markers.read_bytes()))
    print(json.dumps(result, indent=2, allow_nan=False))
