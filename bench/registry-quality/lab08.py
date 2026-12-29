"""Label-blind Rust observations for the v0.22.0 input-binding regression suite."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile

from compare import ROOT, finite_float, unique_keys
from fixtures08 import HERE, REVISIONS, SUITE, cases, digest, encode, requests
from merge_audit import read_json
from projection07 import project

LOCK = "6b4ab19526c6731a7534a2a11595e8ebca7fe9d3e090c390cf905e5b19d6d6bc"
RECEIPT = HERE / "stage08/results.json"
ORDERS = ("original", "reverse", 220801, 220802)


def run(controls, saved):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, batch in (("controls", controls), ("saved", saved)):
            (root / (name + ".json")).write_bytes(encode(batch).encode())
        subprocess.run(["cargo", "test", "--offline", "--locked", "-p", "adler-core",
                        "-p", "adler-server", "--lib", "--", "--ignored", "--exact",
                        "observations08::observe"], check=True, cwd=ROOT, stdout=sys.stderr,
                       env=dict(os.environ, ADLER_LAB08=tmp), timeout=600)
        return [json.loads((root / (name + ".out")).read_bytes(), object_pairs_hook=unique_keys,
                           parse_constant=finite_float, parse_float=finite_float)
                for name in ("controls", "saved")]


def join(batch, replies):
    expected = {r["id"]: digest(r["payload"]) for r in batch}
    if len(expected) != len(batch) or not expected or not isinstance(replies, list):
        raise ValueError("invalid request set or response envelope")
    joined = {}
    for row in replies:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            raise ValueError("missing observation ID")
        key = row["id"]
        if key not in expected or key in joined or row.get("sha256") != expected[key]:
            raise ValueError("unknown, repeated or mismatched observation")
        joined[key] = row
    if joined.keys() != expected.keys():
        raise ValueError("missing observation")
    return joined


def control(case, reply):
    if set(reply) != {"id", "sha256", "outcome"} or reply["outcome"] != case["expected"]:
        raise ValueError("incorrect response control")


def saved(case, reply, revisions):
    fixture = case["fixture"]
    revision = revisions[digest(encode(fixture))]
    if case.get("reject"):
        if (revision is not None or set(reply) != {"id", "sha256", "rejected"}
                or reply["rejected"] != "missing_time"):
            raise ValueError("unexpected missing-date decision")
        return
    if set(reply) != {"id", "sha256", "source_schema", "timestamp", "score_model", "report"}:
        raise ValueError("invalid saved receipt")
    report = reply["report"]
    if (not isinstance(report, dict) or not isinstance(revision, str)
            or not re.fullmatch("[a-f0-9]{64}", revision) or report.get("revision") != revision):
        raise ValueError("wrong source revision")
    if (type(report.get("schema_version")) is not int or report["schema_version"] != 6
            or encode(reply["source_schema"]) != encode(fixture.get("schema_version"))
            or encode(reply["timestamp"]) != encode(fixture.get("created_at_ms"))
            or report.get("undated", False) is not ("created_at_ms" not in fixture)
            or type(reply["score_model"]) is not int or reply["score_model"] != 3):
        raise ValueError("wrong report context")
    for account in report.get("found_accounts", []):
        if encode(account["confidence"]["model_version"]) != "3":
            raise ValueError("wrong account model")
    if project(report, fixture)["outcome"] != case["expected"]:
        raise ValueError("incorrect saved decision")


def ordered(rows, order):
    result = list(rows)
    if order == "reverse":
        result.reverse()
    elif isinstance(order, int):
        random.Random(order).shuffle(result)
    return result


def reject(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise ValueError(f"accepted negative control for {fn.__name__}")


def faults(batch, replies):
    head, *rest, second = sorted(replies, key=lambda row: row["sha256"])
    if head["sha256"] == second["sha256"]:
        raise ValueError("swap requires distinct payloads")
    for bad in (replies[1:], [head, head, *rest], [dict(head, id="foreign"), second, *rest],
                [dict(head, sha256="0"*64), second, *rest],
                [dict(head, id=second["id"]), dict(second, id=head["id"]), *rest]):
        reject(join, batch, bad)
    if join(batch, list(reversed(replies))) != join(batch, replies):
        raise ValueError("reordered responses failed to join")


def stale(rows, replies, revisions):
    paired = list(zip(rows, replies, strict=True))
    clean = {r["fixture"]["username"]: (r["fixture"], reply["report"]) for r, reply in paired
             if r["condition"] == "clean" and r["variant"] is None}
    rejected = Counter()
    for case, reply in paired:
        if case["condition"] != "undated" and case["variant"] != "schema":
            continue
        original, old = clean[case["fixture"]["username"]]
        if (old["revision"] == reply["report"]["revision"]
                or project(old, original) != project(reply["report"], case["fixture"])):
            raise ValueError("expected same verdict with a different revision")
        # Preserve the genuine envelope. Only the report is substituted.
        reject(saved, case, dict(reply, report=old), revisions)
        rejected["undated" if case["condition"] == "undated" else "schema"] += 1
    if rejected != {"undated": 30, "schema": 10}:
        raise ValueError("incomplete stale-report controls")
    return dict(rejected)


def change_one(left, right, controls, sources, revisions, observed):
    """Keep the ID and change exactly one payload in each independent stream."""
    for batch, cases_, alternate, baseline, kind in (
        (left, controls, 1, observed[0], "response"),
        (right, sources, next(i for i, c in enumerate(sources)
                              if c["condition"] == "matrix" and c["fixture"].get("schema_version") == 1
                              and "created_at_ms" in c["fixture"]), observed[1], "schema"),
    ):
        changed = [dict(batch[0], payload=batch[alternate]["payload"]), *batch[1:]]
        if kind == "response":
            replies, _ = run(changed, [])
        else:
            _, replies = run([], changed)
        reject(join, batch, replies)
        updated = join(changed, replies)
        key = batch[0]["id"]
        if {k for k in baseline if updated[k] != baseline[k]} != {key}:
            raise ValueError("a single input changed unrelated observations")
        if kind == "response":
            control(cases_[alternate], updated[key])
            reject(control, cases_[0], updated[key])
        else:
            saved(cases_[alternate], updated[key], revisions)
            reject(saved, cases_[0], updated[key], revisions)


def audit():
    if digest(REVISIONS.read_bytes().decode("utf-8")) != LOCK:
        raise ValueError("reference revisions changed")
    revisions = read_json(REVISIONS)["revisions"]
    groups = cases()
    controls = groups["response_controls"]
    sources = groups["saved_projections"] + groups["matrix"]
    left = requests(controls, "controls")
    right = requests(sources, "saved")
    if (len(controls), len(sources)) != (30, 580) or {digest(r["payload"]) for r in right} != revisions.keys():
        raise ValueError("unexpected fixture roster")
    first = None
    positional_failures = 0
    mock = ["found", "not_found", "uncertain"] * 10
    reject(join, left, mock)
    for order in ORDERS:
        a, b = ordered(left, order), ordered(right, order)
        raw_a, raw_b = run(a, b)
        actual_a, actual_b = join(a, raw_a), join(b, raw_b)
        for case, request in zip(controls, left, strict=True):
            control(case, actual_a[request["id"]])
        for case, request in zip(sources, right, strict=True):
            saved(case, actual_b[request["id"]], revisions)
        current = digest(encode([actual_a, actual_b]))
        if first is None:
            first = current
            faults(a, raw_a)
            faults(b, raw_b)
            rejected = stale(sources, [actual_b[r["id"]] for r in right], revisions)
        elif current != first:
            raise ValueError("order-dependent observations")
        # A positional adapter may echo genuine IDs and digests while ignoring
        # the payload. Evaluate that stronger mock through the same join.
        guesses = join(a, [dict(actual_a[r["id"]], outcome=guess)
                           for r, guess in zip(a, mock, strict=True)])
        try:
            for case, request in zip(controls, left, strict=True):
                control(case, guesses[request["id"]])
        except ValueError:
            if order == "original":
                raise ValueError("original positional control no longer reproduces the defect") from None
            positional_failures += 1
    if positional_failures != 3:
        raise ValueError("fixed positional answers escaped permutation checks")
    change_one(left, right, controls, sources, revisions, (actual_a, actual_b))
    # A single byte changes, without changing JSON semantics or the request ID.
    mutated = [[dict(r, payload=r["payload"] + " ") for r in batch] for batch in (left, right)]
    for original, changed, observed in zip((left, right), mutated, run(*mutated), strict=True):
        mutated_rows = join(changed, observed)
        for item in original:
            reject(join, [item], [mutated_rows[item["id"]]])
    return dict(suite=SUITE, orders=ORDERS, controls=len(left), saved=len(groups["saved_projections"]),
                single_payload_changes=2, unmatched=0, accepted_substitutions=0,
                compatibility=len(groups["matrix"]), missing_time_rejections=sum(v is None for v in revisions.values()),
                stale_rejected=rejected, positional_orders_failed=positional_failures,
                byte_mutations_rejected=len(left)+len(right), revisions_sha256=LOCK, observations_sha256=first)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = audit()
    if args.check and encode(result) != encode(read_json(RECEIPT)):
        raise ValueError("bound observation receipt changed")
    print(json.dumps(result, indent=2, sort_keys=True))
