"""Run reviewed guide commands without a shell. Restrict networking in the caller."""
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

from audit_ephemeral import isolated_env

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples/integration"
STAGES = ROOT / "docs/evidence/v0.24.0"
COMMANDS = "6e8b20b6a7d7adb4b82092d443fd47139a49671ec623820cd6b4af0b06861af5"
MARKER = "private-guide-24-canary"


def commands(guide):
    blocks = re.findall(r"^```sh\n(.*?)^```$", guide, re.M | re.S)
    if hashlib.sha256("\n".join(blocks).encode()).hexdigest() != COMMANDS:
        raise ValueError("changed guide commands need review")
    return [line for block in blocks for line in block.splitlines()]


def run(line, *, failure=None, stdin=None):
    with tempfile.TemporaryDirectory(prefix=MARKER) as home:
        root = Path(home)
        env = isolated_env(root)
        env["ADLER_WATCHLIST"] = str(root / MARKER)
        argv = shlex.split(line)
        if argv[0].startswith("ADLER_BIN="):
            env["ADLER_BIN"] = argv.pop(0).split("=", 1)[1]
        if argv[0] == "python3":
            argv[0] = sys.executable
        if "<" in argv:
            stdin = (ROOT / argv[-1]).read_bytes()
            argv = argv[:-2]
        result = subprocess.run(argv, cwd=ROOT, env=env, capture_output=True, input=stdin, timeout=90)
        if any(root.iterdir()) or MARKER.encode() in result.stdout:
            raise ValueError("unexpected home write or private path in output")
        if failure:
            if result.returncode != failure or result.stdout:
                raise ValueError("expected rejection with empty stdout")
        elif result.returncode:
            raise RuntimeError(result.stderr.decode(errors="replace"))
        else:
            return json.loads(result.stdout)


def check():
    guide = (ROOT / "docs/integrate.md").read_text()
    for term in ("catalog_coverage", "POST /api/coverage", "GET /api/scan/:id/stream"):
        if term not in guide:
            raise ValueError(term)
    raw, cli, http, rust, typed, mcp, report = map(run, commands(guide))
    expected = json.loads((STAGES / "stage01/reference.json").read_bytes())["examples"]["base"][0]["response"]
    if not raw == cli == http["base"] == rust == mcp["base"] == expected:
        raise ValueError("preview drift")
    private = json.loads((FIXTURES / "incomplete.json").read_bytes())
    if not http["execution"] == typed["execution"] == mcp["execution"] == private["execution"]:
        raise ValueError("execution drift")
    if typed["negative_rows"] != 1 or typed["uncertain_rows"] != 1:
        raise ValueError("typed row count drift")
    if report != dict(status="incomplete", negative_rows=1, unresolved_sites=1,
                      unreturned_sites=1, cancelled_sites=0):
        raise ValueError("incomplete report drift")
    for response in (mcp, http):
        if (response["previews"], response["rejected"]) != (6, 3):
            raise ValueError("missing filter case")
    run("target/debug/adler --no-wmn --coverage --format json --toop 50", failure=2)
    run("target/debug/examples/read_report", failure=1,
        stdin=json.dumps(dict(private, schema_version=99)).encode())
    with tempfile.TemporaryDirectory(prefix=MARKER) as tmp:
        history = Path(tmp)
        scan = history / "incomplete-scan.json"
        data = json.loads((FIXTURES / scan.name).read_bytes())
        data["username"] = MARKER
        scan.write_text(json.dumps(data))
        before = scan.read_bytes()
        public = run(f"target/debug/adler --report-scan incomplete-scan --redacted --report-format json "
                     f"--scans-dir {shlex.quote(tmp)}")
        if (public != dict(redacted=True, replayable=False, total=2, found=0, not_found=1, uncertain=1)
                or scan.read_bytes() != before or list(history.iterdir()) != [scan]):
            raise ValueError("redaction or retention drift")
    print(json.dumps(dict(commands=7, routes=4, base=raw, execution=typed["execution"],
                          redacted_fields=len(public)), sort_keys=True))


if __name__ == "__main__":
    check()
