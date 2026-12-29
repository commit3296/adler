"""Check cache conflict handling using only a temporary loopback fixture."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Thread


def audit(binary, candidate=False):
    binary = Path(binary).resolve()
    requests = []
    results = {}

    class Local(BaseHTTPRequestHandler):
        def do_HEAD(self):
            requests.append(self.command)
            self.send_response(status)
            self.end_headers()

        do_GET = do_HEAD

        def log_message(self, *args):
            pass

    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Local) as server:
        root = Path(tmp)
        env = dict(HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp,
                   NO_PROXY="127.0.0.1", PATH=os.defpath)
        if "SystemRoot" in os.environ:
            env["SystemRoot"] = os.environ["SystemRoot"]
        config = dict(name="Local", url=f"http://127.0.0.1:{server.server_port}/{{username}}",
                      regex_check="^fixture$", signals=[dict(kind="status_found", codes=[200]),
                                                         dict(kind="status_not_found", codes=[404])])
        sites = root / "sites.json"
        sites.write_text(json.dumps({"sites": [config]}), encoding="utf-8")

        def observe(name, path, *flags):
            before = len(requests)
            p = subprocess.run([binary, "fixture", "--sites", sites, "--cache-path", path,
                                "--format", "json", *flags], cwd=root, env=env,
                               capture_output=True, text=True, timeout=15)
            if p.returncode not in (0, 1):
                raise RuntimeError(f"{name} failed: {p.stderr}")
            row, = json.loads(p.stdout)
            results[name] = dict(kind=row["kind"], origin=row["confidence"].get("origin"),
                                 requests=len(requests) - before)

        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            positive = root / "positive.json"
            negative = root / "negative.json"
            status = 200
            observe("seed_200", positive)
            status = 404
            observe("seed_404", negative)
            observe("warm", positive)
            observe("no_cache", positive, "--no-cache")
            snapshot = json.loads(positive.read_bytes())
            found, = snapshot["entries"]
            missing, = json.loads(negative.read_bytes())["entries"]
            for case, rows in {
                "positive_first": [found, missing],
                "negative_first": [missing, found],
                "third_repeat": [found, missing, found],
                "identical": [found, found],
            }.items():
                path = root / f"{case}.json"
                path.write_text(json.dumps({**snapshot, "entries": rows}), encoding="utf-8")
                observe(case, path)
        finally:
            server.shutdown()
            thread.join()

    fresh = dict(kind="found", origin="fresh", requests=1)
    cold = dict(kind="not_found", origin="fresh", requests=1)
    warm = dict(kind="found", origin="reused", requests=0)
    expected = dict(seed_200=fresh, seed_404=cold, warm=warm, no_cache=cold,
                    positive_first=cold if candidate else dict(kind="not_found", origin="reused", requests=0),
                    negative_first=cold if candidate else warm, third_repeat=cold if candidate else warm,
                    identical=cold if candidate else warm)
    if results != expected:
        raise RuntimeError(f"Unexpected cache results: {results}")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--candidate", action="store_true")
    args = parser.parse_args()
    print(json.dumps(audit(args.binary, args.candidate), sort_keys=True))
