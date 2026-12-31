"""Rehearse upgrades with local-only inputs and disposable history at capacity."""
import argparse
import json
from pathlib import Path
import shutil
import tempfile
import time

from audit_ephemeral import isolated_env
from audit_parity import require, session
from audit_saved_reports import record, write


def files(root):
    return {p.stem: p.read_bytes() for p in root.glob("*.json")}


def rehearsal(root, stable, candidate):
    backup = root / "backup"
    backup.mkdir()
    sites = write(root, "sites", {"sites": [{
        "name": "Local", "url": "http://127.0.0.1:1/{username}",
        "regex_check": "^rejected$", "signals": [{"kind": "status_found", "codes": [200]}],
    }]})
    # These records resemble completed native scans except for one field.
    for key, extra in [("legacy", {"schema_version": 2}), ("missing", {}),
                       ("conflict", {"started_at": "2020-01-01T00:00:00Z"}),
                       ("alias", {"started_at": "1970-01-01T00:00:00Z"}),
                       ("partial", {"status": "incomplete"})]:
        item = {**record(key, 0), **extra}
        if key == "missing":
            del item["schema_version"]
        write(backup, key, item)
    for i in range(1, 199):
        write(backup, str(i), record(str(i), i))
    original = files(backup)
    working = shutil.copytree(backup, root / "working")
    env = isolated_env(root)
    expected = original.copy()
    for count in (199, 200, 201):
        # A fresh process ensures the previous write can be read after a restart.
        with session(candidate, root, working, sites, env) as request:
            if count > 199:
                require(request("scan/"+key)["status"] == "finished", "restart")
            key = request("scan", {"username": "fixture"})["scan_id"]
            for _ in range(200):
                result = request("scan/"+key)
                if result.get("storage_status") == "saved":
                    break
                time.sleep(.05)
            require(result.get("storage_status") == "saved", "save")
            redacted = request("scan/"+key+"/report?redacted=true&format=json")
            require(redacted == dict(redacted=True, replayable=False, total=1,
                                     found=0, not_found=0, uncertain=1), "redaction")
        actual = files(working)
        expected[key] = actual[key]
        if count == 201:
            del expected["1"]
        require(expected == actual, "protected or unexpected history change")
    restored = shutil.copytree(backup, root / "restored")
    with session(stable, root, restored, sites, env) as request:
        require(request("scan/1/report")["summary"]["found"] == 1, "restored report")
    require(files(restored) == original == files(backup), "rollback")
    return dict(protected=5, writes=3, restarts=2, oldest_evicted=1, restored=len(original))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stable", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(rehearsal(Path(directory), args.stable.resolve(), args.candidate.resolve()),
                         sort_keys=True))
