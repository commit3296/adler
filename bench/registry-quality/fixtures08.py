"""Build label-free payloads and replay the pinned release for source revisions."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile

import lab06
from compare import ROOT
from merge_audit import read_json

SUITE = "bound-observations-v2"
HERE = ROOT / "docs/evidence/v0.22.0"
REVISIONS = HERE / "stage08/revisions.json"


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(text):
    return sha256(text.encode()).hexdigest()


def cases():
    groups = lab06.datasets()
    saved = groups["saved_projections"]
    for rows in groups.values():
        for row in rows:
            if digest(encode(row["fixture"])) != row["fixture_sha256"]:
                raise ValueError("fixture digest changed")
    matrix = []
    for row in saved:
        if row["condition"] != "clean" or row["variant"] is not None:
            continue
        for schema in (None, 1, 2, 3, 4, 5):
            for dated in (False, True):
                fixture = dict(row["fixture"])
                if schema is None:
                    del fixture["schema_version"]
                else:
                    fixture["schema_version"] = schema
                if not dated:
                    del fixture["created_at_ms"]
                matrix.append(dict(row, fixture=fixture, condition="matrix",
                                   reject=not dated and schema in (3, 4, 5)))
    groups["matrix"] = matrix
    return groups


def requests(rows, section):
    return [dict(id=digest(f"{SUITE}/{section}/{i}"), payload=encode(row["fixture"]))
            for i, row in enumerate(rows)]


def reference(binary):
    """Obtain source bindings from v0.21.0 independently of the candidate adapter."""
    baseline = read_json(HERE / "stage01/baseline.json")
    if sha256(binary.read_bytes()).hexdigest() != baseline["binary_sha256"]:
        raise ValueError("wrong v0.21.0 reference binary")
    groups = cases()
    revisions = {}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        history = root / "history"
        history.mkdir()
        env = dict(HOME=tmp, XDG_CACHE_HOME=tmp, XDG_CONFIG_HOME=tmp, PATH=os.defpath)
        for row in groups["saved_projections"] + groups["matrix"]:
            payload = encode(row["fixture"])
            key = digest(payload)
            if key in revisions:
                continue
            source = history / "case.json"
            source.write_bytes(payload.encode())
            result = subprocess.run([binary, "--scans-dir", history, "--report-scan", "case",
                                     "--report-format", "json"], cwd=root, env=env, capture_output=True,
                                    stdin=subprocess.DEVNULL, timeout=20)
            if source.read_bytes() != payload.encode():
                raise ValueError("reference rewrote source")
            if row.get("reject"):
                if result.returncode != 2 or result.stdout or b"missing created_at_ms" not in result.stderr:
                    raise ValueError("unexpected reference rejection")
                revisions[key] = None
            else:
                result.check_returncode()
                revisions[key] = json.loads(result.stdout)["revision"]
    return dict(reference=baseline["binary_sha256"], revisions=revisions)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    print(json.dumps(reference(args.binary.resolve()), indent=2, sort_keys=True))
