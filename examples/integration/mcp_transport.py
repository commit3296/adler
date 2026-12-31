"""Minimal sequential JSON-RPC transport for a temporary local Adler child."""
from contextlib import contextmanager
from http.client import HTTPConnection
from itertools import count
import json
from queue import Queue
import socket
import subprocess
from threading import Thread
import time

PROTOCOL = "2025-06-18"


def stdio(child):
    lines = Queue()

    def read_lines():
        for line in child.stdout:
            lines.put(line)
        lines.put(None)

    Thread(target=read_lines, daemon=True).start()

    def exchange(message):
        child.stdin.write(json.dumps(message) + "\n")
        child.stdin.flush()
        if "id" in message:
            while line := lines.get(timeout=15):
                reply = json.loads(line)
                if "id" in reply:
                    return reply
            raise EOFError("MCP server disconnected")

    return exchange


def streamable_http(child, address):
    for _ in range(200):
        if child.poll() is not None:
            raise RuntimeError("MCP server exited before startup")
        try:
            with socket.create_connection(address, timeout=1):
                break
        except ConnectionRefusedError:
            time.sleep(0.05)
    else:
        raise TimeoutError("MCP server did not start")

    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}

    def exchange(message):
        connection = HTTPConnection(*address, timeout=15)
        try:
            connection.request("POST", "/mcp", json.dumps(message), headers)
            response = connection.getresponse()
            if "id" not in message and response.status in (200, 202):
                return
            if response.status != 200:
                raise RuntimeError(f"MCP HTTP {response.status}")
            if message["method"] == "initialize":
                headers["Mcp-Session-Id"] = response.headers["Mcp-Session-Id"]
                headers["MCP-Protocol-Version"] = PROTOCOL
            if response.headers.get_content_type() == "application/json":
                return json.load(response)
            if response.headers.get_content_type() != "text/event-stream":
                raise ValueError("unexpected HTTP response type")
            # Adler sends one data line per event. Skip priming and progress.
            for line in response:
                if line.startswith(b"data:") and line[5:].strip():
                    event = json.loads(line[5:])
                    if event.get("id") == message["id"]:
                        return event
            raise EOFError("missing SSE result")
        finally:
            connection.close()

    return exchange


@contextmanager
def session(binary, transport, history, env):
    args = ["--mcp"]
    if transport == "http":
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            address = sock.getsockname()
        args = ["--mcp-http", f"{address[0]}:{address[1]}"]
    with subprocess.Popen([binary, *args, "--scans-dir", history], cwd=history.parent,
                          env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as child:
        try:
            exchange = stdio(child) if transport == "stdio" else streamable_http(child, address)
            ids = count(1)

            def request(method, params, *, notification=False):
                message = dict(jsonrpc="2.0", method=method, params=params)
                if notification:
                    return exchange(message)
                message["id"] = next(ids)
                reply = exchange(message)
                if (reply.get("jsonrpc") != "2.0" or reply.get("id") != message["id"]
                        or ("result" in reply) == ("error" in reply)):
                    raise ValueError("invalid JSON-RPC response")
                return reply

            yield request
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
