"""Separate paired diagnostic for a long-lived Web client. Never qualifies a release."""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

import history08 as lab
import measure


@contextmanager
def server(path, version, directory, env):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    command = [path, "--web", "--web-bind", f"127.0.0.1:{port}", "--scans-dir", directory]
    with subprocess.Popen(command, cwd=directory.parent, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as child:
        connection = HTTPConnection("127.0.0.1", port, timeout=measure.TIMEOUT)
        try:
            measure.ready(child, port, version.splitlines()[0].removeprefix("adler "))
            connection.connect()
            connection.auto_open = False
            yield connection
            measure.shutdown(child)
        finally:
            connection.close()
            if child.returncode is None:
                child.kill()


def compare(paths, root):
    env = dict(HOME=str(root), XDG_CACHE_HOME=str(root), XDG_CONFIG_HOME=str(root), PATH=os.defpath)
    binaries = {k: measure.identify(v, env) for k, v in paths.items()}
    measure.check_compatible(dict(baseline=binaries["before"], candidate=binaries["candidate"]))
    if binaries["before"]["sha256"] == binaries["candidate"]["sha256"]:
        raise ValueError("identical binaries")
    directory = root / "history"
    fixture = measure.write_fixture(directory, lab.FILES)
    if fixture["fixture_sha256"] != lab.DIGEST:
        raise ValueError("fixture changed")
    result = dict(fixture=fixture, binaries=binaries, machine=measure.machine(), isolated=False,
                  warmup=3, samples=41, rounds=[], response_sha256={}, complete=False)
    state = {}
    try:
        for number in range(1, 4):
            rows = []
            result["rounds"].append(dict(round=number, samples=rows))
            with ExitStack() as stack:
                clients = {}
                for k in lab.order(number - 1, tuple(paths)):
                    state = dict(round=number, variant=k, operation="startup", run=0)
                    clients[k] = stack.enter_context(server(paths[k], binaries[k]["version"], directory, env))
                for run in range(1, 45):
                    for route, url in lab.ROUTES.items():
                        for k in lab.order(run + number, tuple(paths)):
                            state = dict(round=number, variant=k, operation=route, run=run)
                            client = clients[k]
                            start = time.perf_counter_ns()
                            client.request("GET", url)
                            response = client.getresponse()
                            body = response.read()
                            elapsed = time.perf_counter_ns() - start
                            if response.status != 200 or client.sock is None:
                                raise ValueError("expected successful keep-alive")
                            lab.check_response(route, json.loads(body))
                            digest = hashlib.sha256(body).hexdigest()
                            if result["response_sha256"].setdefault(route, digest) != digest:
                                raise ValueError("response changed")
                            if run > 3:
                                rows.append(dict(variant=k, operation=route, run=run, ns=elapsed))
                state = dict(round=number, operation="shutdown", run=44)
            if measure.fingerprint(directory)["fixture_sha256"] != lab.DIGEST:
                raise ValueError("source changed")
        result["complete"] = True
    except (OSError, RuntimeError, HTTPException, ValueError) as error:
        result["failure"] = dict(state, timeout=isinstance(error, TimeoutError), message=str(error))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arm in ("before", "candidate"):
        parser.add_argument("--" + arm, type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        receipt = compare({k: p.resolve(strict=True) for k, p in vars(args).items()}, Path(folder))
    print(json.dumps(receipt))
    raise SystemExit(int(not receipt["complete"]))
