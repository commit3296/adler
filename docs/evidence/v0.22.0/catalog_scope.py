"""Compare CLI, Web and MCP stdio catalog boundaries. Loopback only, no scans."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from threading import Timer
import urllib.request


def web_names(args, root, env):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{sock.getsockname()[1]}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with subprocess.Popen([*args, "--web", "--web-bind", address, "--ephemeral"],
                          cwd=root, env=env, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as server:
        try:
            for _ in range(100):
                if server.poll() is not None:
                    break
                try:
                    with opener.open(f"http://{address}/api/sites", timeout=3) as response:
                        return [entry["name"] for entry in json.load(response)["sites"]]
                except urllib.error.URLError as error:
                    if not isinstance(error.reason, ConnectionRefusedError):
                        raise
                    time.sleep(0.05)
            raise RuntimeError("Web catalog unavailable")
        finally:
            server.kill()


def catalog(binary, root, flags):
    env = dict(os.environ, HOME=str(root), XDG_CONFIG_HOME=str(root), XDG_CACHE_HOME=str(root))
    args = [binary, "--scans-dir", str(root / "empty"), *flags]
    cli = subprocess.check_output([*args, "--list-sites"], cwd=root, env=env,
                                  text=True, timeout=20).splitlines()
    web = web_names(args, root, env)
    messages = [
        {"id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "catalog-audit", "version": "1"}}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/call", "params": {"name": "list_sites", "arguments": {}}},
    ]
    with subprocess.Popen([*args, "--mcp"], cwd=root, env=env, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        timer = Timer(20, proc.kill)
        timer.start()
        try:
            for message in messages:
                print(json.dumps({"jsonrpc": "2.0", **message}), file=proc.stdin, flush=True)
                if "id" in message:
                    for line in proc.stdout:
                        reply = json.loads(line)
                        if reply.get("id") == message["id"]:
                            result = reply["result"]
                            break
                    else:
                        raise RuntimeError("missing MCP reply")
        finally:
            timer.cancel()
            proc.kill()
    data = result["structuredContent"]
    names = [s["name"] for s in data["sites"]]
    if len(names) != data["total"]:
        raise ValueError("inconsistent MCP total")
    return dict(cli=len(cli), web=len(web), web_matches_cli=sorted(web) == sorted(cli),
                mcp=len(names), mcp_matches_cli=sorted(names) == sorted(cli),
                mcp_outside_cli=len(set(names) - set(cli)), cli_missing_in_mcp=len(set(cli) - set(names)))


def main():
    binary = Path(sys.argv[1]).resolve(strict=True)
    version = subprocess.check_output([binary, "--version"], text=True, timeout=10).splitlines()[0]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "fixture.json").write_text(json.dumps({"sites": [{
            "name": "SyntheticOnly", "url": "https://example.invalid/{username}",
            "signals": [{"kind": "status_found", "codes": [200]}]}]}))
        cases = {"default": [], "base_only": ["--no-wmn"],
                 "private_fixture": ["--sites", "fixture.json"]}
        results = {k: catalog(binary, root, v) for k, v in cases.items()}
        print(json.dumps(dict(version=version, cases=results), indent=2))


if __name__ == "__main__":
    main()
