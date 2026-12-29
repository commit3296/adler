"""Stage 06. Bind offline review batches to the v0.21.0 shipped inputs."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import filters22
import lineage22
import policy22
import tags22
from compare import ROOT
from merge_audit import fingerprint, read_json
from provenance import digest
from review21 import native_review
from review22 import canonical

EVIDENCE = ROOT / "docs/evidence/v0.22.0"
RECEIPT = EVIDENCE / "stage06/batches.json"


def reconcile(records, lineage, categories, blocked):
    missing = {k for k, (row, _) in records.items() if row["upstream"] is None}
    sparse = {k for k, (_, tags) in records.items() if all(t.startswith("source:") for t in tags)}
    if missing != lineage.keys() or sparse != categories.keys():
        raise ValueError("worklist IDs differ from the original missing metadata")
    groups = defaultdict(set)
    for key, decision in categories.items():
        row, tags = records[key]
        if (decision["rule_revision"] != row["rule_revision"]
                or decision["canonical_id"] != row.get("canonical_id")
                or decision["upstream"] != row["upstream"]):
            raise ValueError("category review belongs to a different rule or link")
        scope = row["disposition"]
        if scope == "default":
            scope = "blocked" if key in blocked else "remaining"
        group = "source_only" if tags else "untagged"
        if (scope, group, "unresolved") != (decision["scope"], decision["group"], decision["disposition"]):
            raise ValueError("incorrect review cohort or unreviewed category edit")
        groups[scope, group].add(key)

    batches = defaultdict(set)
    confirmed = {}
    for key, decision in lineage.items():
        row, _ = records[key]
        if row["rule_revision"] != decision["rule_revision"]:
            raise ValueError("lineage belongs to a different rule")
        batch = "changed" if decision["changed_template"] else decision["first_commit"][:7]
        if decision["batch"] != batch:
            raise ValueError("incorrect first appearance batch")
        batches[batch].add(key)
        state = decision["disposition"]
        if state == "confirmed":
            if decision["upstream"] != "sherlock" or decision["changed_template"]:
                raise ValueError("unsupported attribution")
            confirmed[key] = (decision["rule_revision"], decision["upstream"])
        elif state not in {"unresolved", "contested"} or decision["upstream"] is not None:
            raise ValueError("unresolved evidence cannot supply an attribution")

    def counts(keys, reviewed):
        return {"before": len(keys), "after": sum(reviewed[k]["disposition"] != "confirmed" for k in keys),
                "ids_sha256": fingerprint(keys)}

    return {
        "unique_ids": len(missing | sparse), "both": len(missing & sparse),
        "lineage": {name: dict(counts(keys, lineage), dispositions=dict(Counter(
            lineage[k]["disposition"] for k in keys))) for name, keys in batches.items()},
        "categories": {scope + "_" + group: counts(keys, categories) for (scope, group), keys in groups.items()},
        "confirmed_without_categories": len(sparse & confirmed.keys()),
        "confirmed_local_imports": len(confirmed), "imports_sha256": fingerprint(confirmed.items()),
        "unconfirmed_imports": len(missing - confirmed.keys()),
        "raw_missing_upstream": len(missing), "raw_missing_category": len(sparse),
    }


def report(binary, baseline_binary=None):
    records = filters22.inventory()
    _, entries, http, states = native_review(policy22.AS_OF)
    if entries != {k: row for k, (row, _) in records.items()}:
        raise ValueError("native and tagged ledger bindings differ")
    policy = policy22.review(entries, http, states)
    work = reconcile(records, lineage22.verified_rows(), tags22.verified_rows(), policy["blocked"])
    filters = filters22.verify(binary, records)
    if baseline_binary is not None:
        baseline = read_json(EVIDENCE / "stage01/baseline.json")
        if baseline["source"] != filters22.BASE or digest(baseline_binary.read_bytes()) != baseline["binary_sha256"]:
            raise ValueError("expected the pinned v0.21.0 macOS arm64 binary")
        if filters22.verify(baseline_binary, records) != filters:
            raise ValueError("runtime membership differs from v0.21.0")
    return {
        "schema_version": 1, "source": filters22.BASE, "as_of": policy22.AS_OF.isoformat(),
        "review": work, "policy": policy["totals"], "filters": filters,
        "rule_bindings_sha256": fingerprint((k, row["rule_revision"]) for k, row in entries.items()),
        "visibility_sha256": fingerprint((k, row["disposition"], row["restricted"]) for k, row in entries.items()),
        "links_sha256": fingerprint((k, row.get("canonical_id"), row.get("winner_ids")) for k, row in entries.items()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--baseline-binary", type=Path, help="also recheck the original release executable")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = report(args.binary, args.baseline_binary)
    if args.check and canonical(result) != canonical(read_json(RECEIPT)):
        raise ValueError("stage 06 review differs from the frozen receipt")
    print(json.dumps(result, indent=2, sort_keys=True))
