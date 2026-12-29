"""Cross-client receipts. Uses only synthetic files, isolated homes and numeric loopback."""
import argparse
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
from threading import Thread
import time
import urllib.error
import urllib.request

from audit_saved_reports import mcp, record, resource, write

USER = "FixtureMarker07"
KEY = "savedMarker07"
KINDS = ("found", "not_found", "uncertain")


def require(ok, label):
    if not ok:
        raise ValueError(f"parity failure: {label}")


def fixture():
    scan = record(KEY, 1700000000000)
    scan["username"] = USER
    rows = []
    for name, kind, reason in [
        ("Positive", "found", None), ("Negative", "not_found", None),
        ("Input", "uncertain", "username_not_allowed"), ("Limit", "uncertain", "deadline"),
        ("Unavailable", "uncertain", {"network": "PrivateMarker07"}),
        ("Interrupted", "uncertain", "scheduler_closed"),
    ]:
        row = dict(site=name + "Marker07", url=f"https://{name}.invalid/{USER}", kind=kind,
                   elapsed_ms=1)
        if reason:
            row["reason"] = reason
        rows.append(row)
    return dict(scan, site_count=len(rows), outcomes=rows, summary=counts(rows))


def counts(rows):
    return {kind: sum(r["kind"] == kind for r in rows) for kind in KINDS}


def decisions(rows):
    return {r["site"]: [r["kind"], r.get("reason")] for r in rows}


def check_decisions(rows, expected):
    require(len(rows) == len(expected) and decisions(rows) == expected, "rows or duplicates")


def check_execution(view, expected):
    require(view["execution"] == expected, "execution reconciliation")


@contextmanager
def session(binary, root, history, sites, env, *, flags=()):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{sock.getsockname()[1]}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(path, body=None, raw=False):
        req = urllib.request.Request(f"http://{address}/api/{path}",
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        with opener.open(req, timeout=10) as response:
            data = response.read().decode()
        return data if raw else json.loads(data)

    catalog = ["--sites", sites] if sites is not None else []
    with subprocess.Popen([binary, "--web", "--web-bind", address, "--scans-dir", history,
                           *catalog, *flags], cwd=root, env=env, stdout=subprocess.DEVNULL) as proc:
        try:
            for _ in range(150):
                if proc.poll() is not None:
                    raise RuntimeError("server exited before readiness")
                try:
                    request("health")
                    break
                except OSError:
                    time.sleep(.05)
            else:
                raise TimeoutError("web startup")
            yield request
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


def stream(request, route):
    events = []
    for block in request(route + "/stream", raw=True).replace("\r\n", "\n").split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in fields:
            events.append((fields["event"], json.loads(fields["data"])))
    require([e for e, _ in events] == ["start"] + ["outcome"] * (len(events)-2) + ["done"],
            "stream lifecycle")
    rows = [row for _, row in events[1:-1]]
    done = events[-1][1]
    require(rows == done["outcomes"], "stream completion")
    return done


def redaction(text, fmt, summary):
    require("marker07" not in text.lower() and ".invalid" not in text and "revision" not in text,
            "redaction leak")
    if fmt == "json":
        require(json.loads(text) == dict(redacted=True, replayable=False, total=sum(summary.values()),
                                         **summary), "redacted fields")
        return
    lines = [f"Total {sum(summary.values())}", f"Found {summary['found']}",
             f"Not found {summary['not_found']}", f"Uncertain {summary['uncertain']}"]
    if fmt == "markdown":
        expected = "# Adler redacted summary\n\nExact replay unavailable.\n\n"
        expected += "".join(f"- {line}\n" for line in lines)
    else:
        require(fmt == "html", "unknown format")
        expected = ('<!doctype html><html lang="en"><meta charset="utf-8">'
                    '<title>Adler redacted summary</title><body><h1>Adler redacted summary</h1>'
                    '<p>Exact replay unavailable.</p><ul>')
        expected += "".join(f"<li>{line}</li>" for line in lines) + "</ul></body></html>\n"
    require(text.strip() == expected.strip(), "redacted contents")


def tool(run, name, **arguments):
    reply = mcp(run, "tools/call", {"name": name, "arguments": arguments})["result"]
    require(not reply.get("isError"), name)
    return reply["content"][0]["text"]


def saved(run, request, previous):
    source = fixture()
    summary = source["summary"]
    expected = decisions(source["outcomes"])
    route = f"scan/{KEY}"
    snapshot = request(route)
    done = stream(request, route)
    document = resource(run, "scans/" + KEY)
    index = json.loads(tool(run, "get_scan_history", limit=10, username=USER))["scans"]
    listing, = [r for r in index if r["id"] == KEY]
    revision = snapshot["revision"]
    require(bool(revision) and listing["revision"] == revision, "history revision")
    require({k: listing[k] for k in KINDS} == summary, "history summary")
    execution = dict(status="finished", selected=6, completed=2, unresolved=4, excluded=None,
                     unreturned=0, cancelled=0)
    if not previous:
        check_execution(listing, execution)
    for view in (snapshot, done, document):
        require(view["revision"] == revision and view["summary"] == summary, "saved metadata")
        check_decisions(view["outcomes"], expected)
        if not previous:
            check_execution(view, execution)
    receipts = ["web_snapshot", "sse_replay", "mcp_scan_resource", "mcp_history_tool"]
    for fmt in ("json", "markdown", "html"):
        args = ("--report-scan", KEY, "--report-format", fmt)
        cli = run(*args).stdout
        url = route + "/report?format=" + fmt
        web = request(url, raw=True)
        if fmt == "json":
            report = json.loads(cli)
            require(report == json.loads(web) == resource(run, "reports/" + KEY)
                    == json.loads(tool(run, "get_investigation_report", scan_id=KEY)), "report parity")
            require(report["found_accounts"][0]["confidence"]["model_version"] ==
                    (2 if previous else 3), "unexpected interpretation model")
            require(report["revision"] == revision and
                    {k: report["summary"][k] for k in KINDS} == summary, "full report")
            require({r["site"]: r["reason"] for r in report["uncertain_accounts"]} ==
                    {k: v[1] for k, v in expected.items() if v[0] == "uncertain"}, "report reasons")
            receipts.extend(["mcp_report_resource", "mcp_report_tool"])
        else:
            require(cli == web and USER in cli, "full export " + fmt)
            if fmt == "markdown":
                require(cli == tool(run, "get_investigation_report", scan_id=KEY, format=fmt),
                        "MCP markdown")
                receipts.append("mcp_markdown_tool")
        safe = run(*args, "--redacted").stdout
        public = request(url + "&redacted=true", raw=True)
        redaction(safe, fmt, summary)
        redaction(public, fmt, summary)
        require(json.loads(safe) == json.loads(public) if fmt == "json" else safe == public,
                "redacted parity")
        receipts.extend(f"{client}_{mode}_{fmt}" for client in ("cli", "web")
                        for mode in ("full", "redacted"))
    return receipts


def historical(run, request, history, previous):
    # One unrecognized value on a purported negative plus an omitted result.
    # A missing site must never turn into a second negative.
    key = "legacyMarker07"
    source = record(key, 42, site="FutureMarker07", kind="not_found")
    source.update(site_count=2, username="LegacyMarker07")
    unknown = {"future": {"detail": "PrivateMarker07", "value": 7}}
    source["outcomes"][0].update(reason=unknown, evidence=["UnsupportedMarker07"])
    path = write(history, key, source)
    before = path.read_bytes()
    args = ("--report-scan", key, "--report-format", "json")
    result = run(*args, check=False)
    if previous:
        require(result.returncode != 0 and not result.stdout, "legacy unknown reason rejection")
    else:
        result.check_returncode()
        report = json.loads(result.stdout)
        route = "scan/" + key
        require(report == request(route + "/report") == resource(run, "reports/" + key)
                == json.loads(tool(run, "get_investigation_report", scan_id=key)),
                "unknown historical report")
        expected = {"unknown_historical": unknown}
        require(report["uncertain_accounts"][0]["reason"] == expected, "unknown payload")
        summary = dict(found=0, not_found=0, uncertain=1)
        for view in (request(route), stream(request, route), resource(run, "scans/" + key)):
            check_execution(view, dict(selected=2, excluded=None, completed=0, unresolved=1,
                                       cancelled=0, unreturned=1, status="incomplete"))
            require(view["summary"] == summary, "unreturned site became a verdict")
            check_decisions(view["outcomes"], {"FutureMarker07": ["uncertain", expected]})
        for fmt in ("json", "markdown", "html"):
            public = request(route + "/report?redacted=true&format=" + fmt, raw=True)
            redaction(public, fmt, summary)
            redaction(run("--report-scan", key, "--report-format", fmt, "--redacted").stdout,
                      fmt, summary)
        for lang in ("en", "ru"):
            text = run("--report-scan", key, "--report-overview", lang).stdout
            require("PrivateMarker07" not in text, "untrusted text in overview")
    require(path.read_bytes() == before, "historical input modified")
    path.unlink()
    return "rejected" if previous else "opaque_uncertain"


def live(run, request, sites, previous):
    # Closed synthetic registry with one neutral response, one rejected
    # identifier and one intentionally excluded site. Never use the network
    # scanner tools in MCP, which have a separate default registry.
    expected = {"Neutral": ["uncertain", None if previous else "inconclusive_evidence"],
                "Input": ["uncertain", "username_not_allowed"]}
    response = run(USER, "--sites", sites, "--exclude", "Omitted", "--format", "json",
                   "--no-cache", check=False)
    require(response.returncode in (0, 1), "CLI execution failed")
    rows = json.loads(response.stdout)
    check_decisions(rows, expected)
    start = request("scan", {"username": USER, "exclude": ["Omitted"]})
    route = "scan/" + start["scan_id"]
    done = stream(request, route)
    snap = request(route)
    require(done == stream(request, route), "reconnect")
    for view in (snap, done):
        check_decisions(view["outcomes"], expected)
        require(view["summary"] == counts(rows), "live summary")
        if not previous:
            check_execution(view, dict(selected=2, completed=0, unresolved=2, excluded=1,
                                       unreturned=0, cancelled=0, status="finished"))
    try:
        request(route + "/retry", {"site": "Input", "revision": "stale"})
    except urllib.error.HTTPError as exc:
        require(exc.code == 409, "stale revision")
    else:
        raise ValueError("stale retry accepted")
    require(request(route) == snap, "stale retry mutated state")
    return route, snap


def audit(binary, root, port, previous):
    history = root / "history"
    history.mkdir()
    source = write(history, KEY, fixture())
    before = source.read_bytes()
    sites = write(root, "sites", {"sites": [
        dict(name=name, url=f"http://127.0.0.1:{port}/{name}/{{username}}",
             signals=[dict(kind="status_found", codes=[200])],
             **({"regex_check": "^rejected$"} if name == "Input" else {}))
        for name in ("Neutral", "Input", "Omitted")]})
    env = dict(HOME=str(root), XDG_CONFIG_HOME=str(root), XDG_CACHE_HOME=str(root),
               PATH=os.defpath, NO_PROXY="127.0.0.1", USERPROFILE=str(root))
    if "SystemRoot" in os.environ:
        env["SystemRoot"] = os.environ["SystemRoot"]

    def run(*args, check=True, **options):
        return subprocess.run([binary, *args, "--scans-dir", history], check=check, env=env, cwd=root,
                              capture_output=True, text=True, timeout=20, **options)

    with session(binary, root, history, sites, env) as request:
        receipts = saved(run, request, previous)
        legacy = historical(run, request, history, previous)
        route, snapshot = live(run, request, sites, previous)
    with session(binary, root, history, sites, env) as request:
        require(snapshot == request(route), "restart snapshot")
        replayed = stream(request, route)
        fields = ["revision", "outcomes", "summary"]
        if not previous:
            fields.append("execution")
        for key in fields:
            require(replayed[key] == snapshot[key], "restart stream " + key)
        raw = resource(run, "scans/" + route.split("/")[1])
        require(raw["outcomes"] == snapshot["outcomes"], "restart MCP rows")
        if not previous:
            check_execution(raw, snapshot["execution"])
    require(before == source.read_bytes(), "saved input modified")
    digest = hashlib.sha256(before).hexdigest()
    require(digest ==
            "796aa5cb75b9b630f7448c2d713dc990ae5d7587376d02197df3e232e19541b9",
            "unreviewed fixture")
    manifest = root / "private.json"
    run("--report-scan", KEY, "--report-manifest", manifest)
    source.rename(root / "detached.json")
    replay = run("--replay-manifest", manifest, check=False)
    require(replay.returncode != 0 and not replay.stdout and "missing" in replay.stderr,
            "missing replay input")
    return dict(historical_unknown=legacy, model=2 if previous else 3,
                fixture_sha256=digest, saved=receipts,
                loopback=["cli_json", "web_snapshot", "sse_completion", "sse_reconnect",
                          "stale_retry", "web_restart", "sse_restart", "mcp_reload"],
                missing_replay_rejected=True, source_preserved=True, redaction_leaks=0,
                no_vote_reason=None if previous else "inconclusive_evidence",
                execution_checked=not previous)


class Neutral(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(204)
        self.end_headers()

    do_HEAD = do_GET

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--previous", action="store_true", help="v0.20.0 wire contract")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp, ThreadingHTTPServer(("127.0.0.1", 0), Neutral) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            print(json.dumps(audit(args.binary.resolve(), Path(temp), server.server_port,
                                   args.previous), indent=2, sort_keys=True))
        finally:
            server.shutdown()
            worker.join()
