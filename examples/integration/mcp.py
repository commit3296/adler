"""Try offline MCP discovery, coverage and a separate fictional report."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from mcp_transport import PROTOCOL, session

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "bench/registry-quality")]

from audit_ephemeral import isolated_env
from integration24 import verify


def discover(request):
    hello = request("initialize", {
        "protocolVersion": PROTOCOL, "capabilities": {},
        "clientInfo": {"name": "adler-example", "version": "1"},
    })["result"]
    if hello["protocolVersion"] != PROTOCOL or "tools" not in hello["capabilities"]:
        raise ValueError("incompatible MCP server")
    request("notifications/initialized", {}, notification=True)
    tools = request("tools/list", {})["result"]["tools"]
    coverage, = [tool for tool in tools if tool["name"] == "catalog_coverage"]
    if "outputSchema" not in coverage:
        raise ValueError("catalog_coverage needs Adler with stage 06 schema discovery")
    return coverage


def call(request, name, arguments, *, expect_error=False):
    reply = request("tools/call", {"name": name, "arguments": arguments})
    if "error" in reply:
        raise RuntimeError(f"protocol error {reply['error']['code']}")
    result = reply["result"]
    if result.get("isError", False) is not expect_error:
        raise ValueError(f"unexpected tool status for {name}")
    data = result["structuredContent"]
    block, = result["content"]
    if block["type"] != "text" or json.dumps(data, sort_keys=True) != json.dumps(
            json.loads(block["text"]), sort_keys=True):
        raise ValueError("structured and text results disagree")
    return data


def check(binary, transport, root):
    examples = json.loads((ROOT / "docs/evidence/v0.24.0/stage01/reference.json").read_bytes())["examples"]
    history = root / "history"
    history.mkdir()
    with session(binary, transport, history, isolated_env(root)) as request:
        tool = discover(request)
        successes, errors = [], []
        for case in examples["base"]:
            data = call(request, tool["name"], case["request"])
            verify(case["response"], data)
            successes.append(data)
        for args in examples["invalid"]:
            error = call(request, tool["name"], args, expect_error=True)
            verify({"error": "invalid_filter"}, error)
            errors.append(error)
        failure = request("tools/call", {"name": "unknown_tool", "arguments": {}})
        if failure["error"]["code"] != -32602 or any(history.iterdir()):
            raise ValueError("unexpected protocol error or history write")

        # Only this step needs a saved scan. Never open the user's history.
        snapshot = history / "incomplete-scan.json"
        original = (HERE / snapshot.name).read_bytes()
        snapshot.write_bytes(original)
        report = call(request, "get_investigation_report", {"scan_id": snapshot.stem})
        verify(json.loads((HERE / "incomplete.json").read_bytes()), report)
    if list(history.iterdir()) != [snapshot] or snapshot.read_bytes() != original:
        raise ValueError("report changed history")
    return dict(tool=tool, successes=successes, errors=errors, report=report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--transport", choices=["stdio", "http"])
    parser.add_argument("--validate-schema", action="store_true", help="requires Node and npm ci")
    args = parser.parse_args()
    transports = [args.transport] if args.transport else ["stdio", "http"]
    first = None
    for transport in transports:
        with tempfile.TemporaryDirectory() as tmp:
            result = check(args.binary.resolve(), transport, Path(tmp))
        if first is not None and result != first:
            raise ValueError("MCP transports disagree")
        first = result
        if args.validate_schema:
            subprocess.run(["node", ROOT / "scripts/validate_mcp24.mjs"],
                           input=json.dumps(result), text=True, check=True, timeout=20)
    print(json.dumps(dict(transports=transports, base=result["successes"][0],
                          previews=len(result["successes"]), rejected=len(result["errors"]),
                          execution=result["report"]["execution"]), sort_keys=True))


if __name__ == "__main__":
    main()
