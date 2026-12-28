"""Characterize synthetic saved records and a loopback-only cache fixture."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Thread

from audit_saved_reports import record, write


def saved(run, directory):
    def report(*flags):
        return run("--scans-dir", directory, "--report-scan", "case",
                   "--report-format", "json", *flags)

    def fact(kind, value, **attributes):
        source = {"site": "Example", "url": "https://example.invalid/fixture",
                  "origin": "extractor", **attributes}
        return dict(kind=kind, value=value, source=source)

    results = {}
    for name, patch in {
        "control": {},
        "repeat": {"evidence": ["status", " status "]},
        "case_change": {"evidence": ["status", "STATUS"]},
        "foreign": {"profile_evidence": [fact("username", "other", site="Another",
                                               url="https://example.invalid/other")]},
        "blank": {"profile_evidence": [fact("bio", "")]},
        "unknown_model": {"confidence": dict(score=99, model_version=500, label="high")},
    }.items():
        data = record("case", 2000)
        data["outcomes"][0].update({"evidence": ["status"]}, **patch)
        write(directory, "case", data)
        result = report()
        score = result["found_accounts"][0]["confidence"]
        results[name] = {
            "legacy_model": score.get("legacy_model_version"),
            "score": score["score"], "model": score.get("model_version"),
            "label": score["label"], "verification": score.get("verification"),
            "reasons": [r["kind"] for r in score.get("reasons", [])],
            "profile_count": result["summary"]["found_with_profile_evidence"],
            "limitations": [l["kind"] for l in result.get("limitations", [])],
        }

    write(directory, "old", record("old", 1000))
    for name, verdict, reason in [("negative", "not_found", None),
                                  ("unknown", "uncertain", "deadline"),
                                  ("contradiction", "not_found", "deadline")]:
        data = record("case", 2000, kind=verdict)
        if reason:
            data["outcomes"][0]["reason"] = reason
        write(directory, "case", data)
        result = report()
        results[name] = {
            "redacted": report("--redacted"),
            "events": [e["kind"] for e in result.get("timeline", []) if e["scan_id"] == "case"],
            "limitations": [l["kind"] for l in result.get("limitations", [])],
        }

    for case in ["same", "time_only", "changed"]:
        for key, ts in [("old", 1000), ("case", 2000)]:
            data = record(key, ts)
            text = "editedFixture" if case == "changed" and key == "case" else "fixed"
            evidence = fact("bio", text, observed_at_ms=ts if case == "time_only" else 1000)
            data["outcomes"][0]["profile_evidence"] = [evidence]
            write(directory, key, data)
        results[case] = [e["kind"] for e in report().get("timeline", []) if e["scan_id"] == "case"]
    for fmt in ("markdown", "html"):
        export = run("--scans-dir", directory, "--report-scan", "case", "--report-format", fmt,
                     raw=True)
        results[fmt] = "editedFixture" in export and "evidence_changed" in export
    return results


def loopback(run, root):
    requests = []

    class Local(BaseHTTPRequestHandler):
        def do_HEAD(self):
            requests.append(self.command)
            self.send_response(200)
            self.end_headers()

        do_GET = do_HEAD

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Local) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def observe(allowed, expected_status=200, *flags):
            before = len(requests)
            config = dict(name="Local", url=f"http://127.0.0.1:{server.server_port}/{{username}}",
                          regex_check=allowed, signals=[dict(kind="status_found", codes=[expected_status])])
            write(root, "sites", {"sites": [config]})
            row, = run("fixture", "--sites", root / "sites.json", "--cache-path", root / "cache.json",
                       "--format", "json", *flags, allowed_codes=(0, 1))
            if isinstance(row.get("reason"), dict):
                raise RuntimeError(f"loopback fixture failed: {row['reason']}")
            return dict(kind=row["kind"], reason=row.get("reason"), origin=row["confidence"].get("origin"),
                        requests=len(requests) - before)

        try:
            seed = observe("^fixture$")
            if seed["kind"] != "found" or seed["requests"] != 1:
                raise RuntimeError(f"invalid seed: {seed}")
            return {
                "seed": seed,
                "unchanged": observe("^fixture$"),
                "eligibility_changed": observe("^other$"),
                "eligibility_cold": observe("^other$", 200, "--no-cache"),
                "signal_changed": observe("^fixture$", 201),
            }
        finally:
            server.shutdown()
            thread.join()


def audit(binary):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        history = root / "history"
        history.mkdir()
        env = dict(HOME=tmp, XDG_CACHE_HOME=tmp, XDG_CONFIG_HOME=tmp,
                   PATH=os.defpath, NO_PROXY="127.0.0.1")
        if "SystemRoot" in os.environ:
            env["SystemRoot"] = os.environ["SystemRoot"]

        def run(*args, allowed_codes=(0,), raw=False):
            p = subprocess.run([binary, *args], cwd=root, env=env, capture_output=True,
                               text=True, timeout=15)
            if p.returncode not in allowed_codes:
                raise RuntimeError(p.stderr)
            return p.stdout if raw else json.loads(p.stdout)

        return dict(suite="result-integrity-v1",
                    version=subprocess.check_output([binary, "--version"], text=True).splitlines()[0],
                    saved=saved(run, history), loopback=loopback(run, root))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = audit(args.binary.resolve())
    print(json.dumps(result, indent=2))
    if args.check:
        saved, cache = result["saved"], result["loopback"]
        checks = {
            "model": saved["control"]["model"] == 3 and saved["unknown_model"]["legacy_model"] == 500,
            "support": all(saved[k] == saved["control"] for k in ("foreign", "blank", "repeat", "case_change"))
                       and "missing_profile_evidence" in saved["control"]["limitations"],
            "time": saved["time_only"] == saved["same"] == [],
            "content": saved["changed"] == ["evidence_changed"] and saved["markdown"] and saved["html"],
            "negative": saved["negative"]["events"] == ["removed_found"],
            "conflict": saved["unknown"]["events"] == saved["contradiction"]["events"] == []
                        and saved["contradiction"]["redacted"]["uncertain"] == 1,
            "hit": cache["unchanged"]["origin"] == "reused" and cache["unchanged"]["requests"] == 0,
            "eligibility": cache["eligibility_changed"] == cache["eligibility_cold"]
                           and cache["eligibility_cold"]["kind"] == "uncertain"
                           and cache["eligibility_cold"]["requests"] == 0,
            "changed": cache["signal_changed"]["requests"] == 1 and cache["signal_changed"]["kind"] != "found",
        }
        failed = [key for key, ok in checks.items() if not ok]
        if failed:
            raise SystemExit(f"Integrity failures {failed}")
