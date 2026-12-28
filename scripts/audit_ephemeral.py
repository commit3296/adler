"""Exercise CLI and Web ephemeral storage in one isolated home with a synthetic site."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import urllib.request


def isolated_env(root):
    locations = ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CACHE_HOME",
                 "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "TMP", "TEMP", "TMPDIR")
    env = dict.fromkeys(locations, str(root))
    env.update(PATH=os.defpath, NO_PROXY="127.0.0.1")
    if "SystemRoot" in os.environ:
        env["SystemRoot"] = os.environ["SystemRoot"]
    return env


def check_cli(binary, root, sites, history, env):
    # No profile request can pass this input constraint. An explicit cache
    # location tests that ephemeral mode still disables persistence.
    result = subprocess.run(
        [binary, "fixture", "--ephemeral", "--format", "json", "--sites", sites,
         "--cache-path", root / "cache.json", "--scans-dir", history],
        cwd=root, env=env, capture_output=True, text=True, timeout=20,
    )
    if result.returncode != 1:
        raise RuntimeError("expected an inconclusive CLI scan")
    row, = json.loads(result.stdout)
    if row["kind"] != "uncertain" or row["reason"] != "username_not_allowed":
        raise RuntimeError("CLI fixture returned unexpected evidence")


def run_fixture(binary, root, *, ephemeral, constraint="^nevermatches$"):
    history = root / "history"
    history.mkdir()
    marker = history / "prior.json"
    if ephemeral:
        marker.write_text('{"scan_id":"prior","username":"previous","outcomes":[]}', encoding="utf-8")
    sites = root / "sites.json"
    sites.write_text(json.dumps({"sites": [{
        "name": "Local", "url": "http://127.0.0.1:1/{username}",
        "signals": [{"kind": "status_found", "codes": [200]}],
        "regex_check": constraint,
    }]}), encoding="utf-8")

    def snapshot():
        return {str(p.relative_to(root)): p.read_bytes() if p.is_file() else None
                for p in root.rglob("*")}

    before = snapshot()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{sock.getsockname()[1]}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(path, body=None):
        req = urllib.request.Request(
            f"http://{address}/api/{path}",
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        with opener.open(req, timeout=5) as response:
            if response.headers.get("Cache-Control") != "no-store":
                raise RuntimeError("case response may be cached")
            return json.load(response)

    env = isolated_env(root)
    if ephemeral:
        check_cli(binary, root, sites, history, env)
        if before != snapshot():
            raise RuntimeError("ephemeral CLI changed the temporary home")
    with subprocess.Popen(
        [binary, "--web", "--web-bind", address, *(["--ephemeral"] if ephemeral else []), "--scans-dir", history,
         "--sites", sites], env=env, cwd=root, stdout=subprocess.DEVNULL,
    ) as server:
        try:
            for _ in range(150):
                if server.poll() is not None:
                    raise RuntimeError("server exited during startup")
                try:
                    request("health")
                    break
                except OSError:
                    time.sleep(0.05)
            else:
                raise TimeoutError("server startup")
            if request("scans"):
                raise RuntimeError("ephemeral session loaded durable history")
            scan = request("scan", {"username": "fixture"})
            route = "scan/" + scan["scan_id"]
            for _ in range(100):
                result = request(route)
                if result.get("status") == "finished":
                    break
                time.sleep(0.05)
            expected = "ephemeral" if ephemeral else "saved"
            if result.get("status") != "finished" or result.get("storage_status") != expected:
                raise RuntimeError(f"expected completed {expected} result")
            summary = request(route + "/report?format=json&redacted=true")
            if summary != dict(total=1, found=0, not_found=0, uncertain=1,
                               redacted=True, replayable=False):
                raise RuntimeError("redacted response disagrees with fixture")
            if ephemeral:
                rows = request("scans")
                if [row["scan_id"] for row in rows] != [scan["scan_id"]]:
                    raise RuntimeError("expected only the in-memory result")
                if before != snapshot():
                    raise RuntimeError("ephemeral Web session changed files before shutdown")
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
    if ephemeral and before != snapshot():
        raise RuntimeError("ephemeral session changed the temporary home")
    return scan["scan_id"]


def audit(binary, root):
    run_fixture(binary, root, ephemeral=True)
    return dict(cli_unchanged=True, web_unchanged=True, prior_history_hidden=True,
                prior_history_preserved=True, redacted_counts_verified=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(audit(args.binary.resolve(), Path(directory)), indent=2))
