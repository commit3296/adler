"""Check a local Adler binary against offline coverage and saved-report examples."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
from urllib.error import HTTPError

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "bench/registry-quality")]

from audit_ephemeral import isolated_env
from audit_parity import session
from integration24 import verify


def check(binary, root, *, include_base=False):
    source = ROOT / "docs/evidence/v0.24.0/stage01/reference.json"
    examples = json.loads(source.read_bytes())["examples"]
    history = root / "history"
    history.mkdir()

    # The helper waits for /api/health, disables proxies and closes its own server.
    with session(binary, root, history, None, isolated_env(root), flags=["--no-wmn"]) as request:
        for index, example in enumerate(examples["base"]):
            preview = request("coverage", example["request"])
            verify(example["response"], preview)
            if index == 0:
                base = preview
        for invalid in examples["invalid"]:
            try:
                request("coverage", invalid)
            except HTTPError as error:
                with error:
                    if error.code != 400 or json.load(error)["error"] != "invalid_filter":
                        raise
            else:
                raise ValueError("invalid preview unexpectedly succeeded")
        if list(history.iterdir()) or request("scans"):
            raise ValueError("preview created a scan")

        snapshot = history / "incomplete-scan.json"
        original = (HERE / snapshot.name).read_bytes()
        snapshot.write_bytes(original)
        report = request(f"scan/{snapshot.stem}/report")
        verify(json.loads((HERE / "incomplete.json").read_bytes()), report)
        if snapshot.read_bytes() != original:
            raise ValueError("report rewrote saved history")
        return dict(previews=len(examples["base"]), rejected=len(examples["invalid"]),
                    execution=report["execution"], **({"base": base} if include_base else {}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--include-base", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(check(args.binary.resolve(), Path(tmp), include_base=args.include_base), sort_keys=True))
