"""Run the pinned invariant matrix with the v0.23 directory diagnostics."""
import argparse
import json
import sys
import tempfile
from pathlib import Path

from invariants import MANIFEST, ROOT, digest, evaluate, read_manifest

sys.path.insert(0, str(ROOT / "scripts"))
import audit_saved_reports23 as probe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        saved = probe.audit(args.binary.resolve(), Path(temp))
    if not all(saved["checks"].values()):
        raise SystemExit(f"Saved report contract failed: {saved['checks']}")
    result = evaluate(read_manifest(), saved["consumer_checks"])
    result.update(version=saved["version"], manifest_sha256=digest(MANIFEST),
                  saved_probe_sha256=digest(Path(probe.__file__)))
    print(json.dumps(result, indent=2, sort_keys=True))
    return int(bool(result["failed"]))


if __name__ == "__main__":
    raise SystemExit(main())
