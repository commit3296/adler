"""Run in the v0.22.0 source checkout with its release binary. Offline counts only."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path.cwd() / "bench/registry-quality"))
from filters22 import inventory, selections
from tags22 import paired, FILES, HERE, read_json, BLOCKS, descriptive


def audit(binary, tmp, reviewed=None):
    records = inventory()
    pairs = {k: v for file in FILES for k, v in paired(file).items()}
    policy = read_json(HERE / "review21.json")
    ranked = {k: s["popularity"] for k, (s, _) in pairs.items() if "popularity" in s}
    out = {"ranked_raw": len(ranked), "scopes": {}}
    tags = Counter()
    cases = list(selections(records))
    visible = cases[0][1]
    for n in (5, 10, 25, 50, 100, 500):
        cases.append((("--top", str(n)), {k for k in visible if ranked.get(k, n+1) <= n}))
    def preview(case):
        flags, _ = case
        result = subprocess.check_output(
            [binary, "--coverage", "--format", "json", *flags], cwd=tmp, timeout=30,
            env=dict(PATH=os.defpath, HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp))
        return json.loads(result)

    with ThreadPoolExecutor(max_workers=3) as pool:
        previews = list(pool.map(preview, cases))
    for (flags, keys), actual in zip(cases, previews, strict=True):
        plain = bad = both = upstream = gaps = 0
        for k in keys:
            site, row = pairs[k]
            blocks = BLOCKS.intersection(policy.get(k, [])[2:])
            plain += "block_plaintext" in blocks
            bad += "quarantine_constraint" in blocks
            both += len(blocks) == 2
            upstream += not row["upstream"]
            gaps += not descriptive(site)
        blocked = plain + bad - both
        expected = dict(schema_version=1, catalog="base" if flags == ("--no-wmn",) else "combined",
                        lineage="bundled", listed=len(keys), plaintext_blocked=plain,
                        unsupported_constraints=bad, overlap=both, policy_blocked=blocked,
                        eligible_ceiling=len(keys)-blocked, unknown_upstream=upstream,
                        without_non_source_tag=gaps, unknown_validation=len(keys))
        # Compare candidate totals on the original denominator. Require the
        # exact reviewed delta for this selection, including empty subsets.
        if reviewed is not None:
            top = int(flags[1]) if flags and flags[0] == "--top" else None
            prior = visible if top is not None else keys
            with_rank = len(prior & ranked.keys())
            state = ("empty" if not prior else "rank_empty" if not keys else
                     "all_blocked" if blocked == len(keys) else "partial" if blocked else "unblocked")
            expected.update(schema_version=2, top=top, state=state, ranked=with_rank,
                            unranked=len(prior)-with_rank,
                            above_top=with_rank-len(keys) if top is not None else 0,
                            unknown_upstream=upstream-len(keys.intersection(reviewed)))
        if json.dumps(actual, sort_keys=True) != json.dumps(expected, sort_keys=True):
            raise ValueError((flags, actual, expected))
        # Project back only after the entire candidate payload has matched.
        if reviewed is not None:
            for field in ("state", "top", "ranked", "unranked", "above_top"):
                del actual[field]
            actual.update(schema_version=1, unknown_upstream=upstream)
        if flags and flags[0] == "--tag":
            tags["total"] += 1
            tags["empty"] += not keys
            tags["fully_blocked_nonempty"] += bool(keys) and blocked == len(keys)
            tags["partly_blocked"] += 0 < blocked < len(keys)
            tags["unblocked_nonempty"] += bool(keys) and blocked == 0
        elif not flags or flags[0] != "--exclude-tag":
            out["scopes"][" ".join(flags) or "default"] = actual
    return dict(out, checked=len(cases), tag_filters=dict(tags))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        reviewed = read_json(Path(sys.argv[2])) if len(sys.argv) == 3 else None
        print(json.dumps(audit(Path(sys.argv[1]).resolve(strict=True), tmp, reviewed),
                         indent=2, sort_keys=True))
