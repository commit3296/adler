"""Compare v6 saved reports with frozen v5 decisions without changing probe06."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from compare import finite_float, unique_keys
from probe06 import _decision


def project(report, fixture):
    """Validate the new scope independently before projecting the historical fields."""
    if report["schema_version"] != 6 or not report["revision"]:
        raise ValueError("expected a versioned private saved report")
    scope = report["execution"]
    counts = [scope[k] for k in ("completed", "unresolved", "cancelled", "unreturned")]
    if (any(type(n) is not int or n < 0 for n in [*counts, scope["selected"]])
            or sum(counts) != scope["selected"] or scope["selected"] != fixture["site_count"]
            or scope["excluded"] is not None or scope["cancelled"] != 0
            or scope["status"] != ("incomplete" if scope["unreturned"] else "finished")):
        raise ValueError("inconsistent execution counts in frozen cohort")
    if report.get("undated", False) != ("created_at_ms" not in fixture):
        raise ValueError("observation time state differs")
    legacy = {key: value for key, value in report.items() if key != "execution"}
    legacy["schema_version"] = 5
    return _decision(legacy, fixture)


def observe(binary, cases):
    results = []
    for case in cases:
        if case.get("exclusion") is not None:
            continue
        fixture = case["fixture"]
        payload = json.dumps(fixture, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        digest = hashlib.sha256(payload).hexdigest()
        if digest != case["fixture_sha256"] or fixture["scan_id"] != "case":
            raise ValueError("unexpected frozen input")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history = root / "history"
            history.mkdir()
            source = history / "case.json"
            source.write_bytes(payload)
            env = dict(HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp, PATH=os.defpath,
                       USERPROFILE=tmp, APPDATA=tmp, LOCALAPPDATA=tmp)
            if "SystemRoot" in os.environ:
                env["SystemRoot"] = os.environ["SystemRoot"]
            raw = subprocess.check_output([binary.resolve(), "--scans-dir", history, "--report-scan",
                                           "case", "--report-format", "json"], cwd=root, env=env,
                                          timeout=20, stdin=subprocess.DEVNULL)
            if list(history.iterdir()) != [source] or source.is_symlink() or source.read_bytes() != payload:
                raise ValueError("saved source changed")
            report = json.loads(raw, object_pairs_hook=unique_keys, parse_constant=finite_float,
                                parse_float=finite_float)
            results.append(dict(id=case["id"], fixture_sha256=digest, **project(report, fixture)))
    return results
