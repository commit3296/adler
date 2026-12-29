"""Stage 10. Compare resolved pairs separately from synthetic build rehearsals."""
import argparse
from pathlib import Path
import sys

import blind23
import dryrun23
import inference23
import pair23
import panel23
from merge_audit import read_json
from provenance import digest
from review22 import canonical
from snapshot import digest as file_digest

REPORT = dryrun23.OUT / "comparison.json"


def summary(rows, totals, eligible):
    """Only aggregate, disclosure-checked tables can leave the steward environment."""
    counts = totals["counts"]
    represented = len({r["site"] for r in rows})
    if (represented != counts["represented"] or represented > eligible
            or counts["resolved"] != len(rows) + counts["related"]
            or counts["offered"] != sum(counts[k] for k in ("resolved", "excluded", "withdrawn", "disputed"))):
        raise ValueError("unreconciled panel totals")
    analysis = inference23.analyze(rows, totals["support"])
    hidden = panel23._small(totals) or panel23._small(analysis)
    return dict(status=analysis["status"], suppressed=hidden,
                gain_proven=analysis["gain_proven"] and not hidden,
                live_accuracy=None, eligible=eligible,
                representation=None if hidden or not eligible else represented / eligible,
                accounting=None if hidden else totals, analysis=None if hidden else analysis)


def evaluate_once(vault, reviews, *, as_of, prior, invited, directory, artifacts, observe, registration):
    """Private custodian API. Requires an independently frozen, authorized evaluation plan.

    The observer is trusted to execute the indicated test binary on payloads only.
    The public pre-intake registration cannot open the blind partition.
    """
    plan = read_json(panel23.PLAN)
    if (plan["intake_open"] is not True or plan["blind_set_opened"] is not False
            or plan.get("candidate_final") is not True
            or plan.get("evaluation_sha256") != digest(canonical(registration))):
        raise ValueError("no approved blind evaluation")
    pins = dryrun23.freeze(artifacts)
    if pins != registration["artifacts"]:
        raise ValueError("unregistered artifacts")
    reviews, prior = list(reviews), list(prior)
    records = vault.records(as_of)
    totals = panel23.account(records, reviews, invited=invited, as_of=as_of, prior=prior)
    if not totals["support"]["sufficient"]:
        raise ValueError("insufficient evidence")
    roster = pair23.roster(records, reviews, as_of=as_of, prior=prior)
    decisions = blind23.assess(reviews, prior=prior)
    answers = {r["id"]: decisions[r["id"]]["answerable"] for r in roster}
    if digest(canonical([roster, answers])) != registration["roster_sha256"]:
        raise ValueError("changed roster or review")
    # Decoded inputs run through the Rust test executables, never the CLI.
    builds = dict(adapter_sha256=pins["adapter_sha256"], **{
        side + "_sha256": pins["executables"][side + "_core"] for side in dryrun23.SIDES})

    def run(side, batch):
        binary = artifacts["stable_core" if side == "baseline" else "candidate_core"]
        return observe(binary, batch)

    rows = pair23.once(directory, roster, builds, lambda key: vault.read(key, as_of), run)
    if dryrun23.freeze(artifacts) != pins or vault.records(as_of) != records:
        raise ValueError("permissions or builds changed during evaluation")
    for row in rows:
        row["answerable"] = answers[row["id"]]
    return summary(rows, totals, plan["design"]["eligible"])


def public_cut():
    plan = read_json(panel23.PLAN)
    panel23.verify(panel23.PLAN, panel23.registration(plan["builds"]["candidate_sha256"]))
    panel = panel23.report()
    panel23.verify(panel23.REPORT, panel)
    panel23.verify(dryrun23.REHEARSAL, dryrun23.rehearsal())
    if plan["intake_open"] or plan["blind_set_opened"] or panel["totals"]["counts"]["offered"]:
        raise ValueError("expected the pre-intake cut only")
    pairs = pair23.join([], [], [], plan["builds"])
    return dict(schema_version=1, as_of=panel["as_of"], blind_set_opened=False,
                panel_sha256=file_digest(panel23.REPORT), rehearsal_sha256=file_digest(dryrun23.REHEARSAL),
                policy={name: file_digest(Path(__file__).with_name(name)) for name in
                        ("pair23.py", "metrics23.py", "inference23.py", "compare23.py")},
                **summary(pairs, panel["totals"], panel["eligible"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--require-gain", action="store_true")
    args = parser.parse_args()
    result = public_cut()
    if args.check or args.require_gain:
        panel23.verify(REPORT, result)
    print(panel23.render(result), end="")
    if args.require_gain and not result["gain_proven"]:
        print("no supported accuracy gain", file=sys.stderr)
        raise SystemExit(1)
