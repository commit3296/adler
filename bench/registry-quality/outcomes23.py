"""Stage 11 public aggregates from the reviewed regression runs and pre-intake cut."""
from collections import Counter

import compare23
import controls23
import dryrun23
import gate23
import lab06
import panel23
import policy23
from compare import ROOT
from merge_audit import read_json
from snapshot import digest

RECEIPTS = (gate23.FREEZE, gate23.REVIEWS, gate23.RESULT, panel23.PLAN, panel23.REPORT,
            dryrun23.PINS, dryrun23.REHEARSAL, compare23.REPORT)
# These two receipts transitively bind inputs, reviews, adapter and executable pins.
CONTROL_LOCK = "3c39b435aecaeeac8abc5c1ac0d9af822a8c2a4ce334653f87fdbc82605460b2"
PANEL_LOCK = "44de177f530d0e8399b97d8ac4d948ebc23df920fb4c99b29c41bc02c53e08b9"


def _historical():
    # Rebuild the stage 08 expected tie from the frozen labels. Actual output
    # is recorded separately and must match it byte for byte.
    rows = controls23.rows()
    freeze = gate23.preflight(rows)
    gate23.verify(gate23.FREEZE, freeze)
    answers = {r["id"]: r["expected"] for r in rows}
    history = freeze["policy"]["archived"]
    gate23.verify(gate23.RESULT, dict(
        schema_version=1, usage="regression_only", independent_support=0,
        preflight_sha256=digest(gate23.FREEZE), reviews_sha256=digest(gate23.REVIEWS),
        decision_source_sha256=digest(ROOT / "adler-core/src/site.rs"),
        historical=history, controls=gate23.score(rows, answers),
        by_split={split: dict(Counter(r["expected"] for r in rows if r["split"] == split))
                  for split in freeze["design"]["splits"]}))
    targets = read_json(policy23.POLICY)["targets"]
    votes = read_json(policy23.PAIRS)["votes"]
    decisions = {r["parent"]: r["baseline"]["outcome"] for r in votes}
    missed = sum(decisions[k] != target for k, target in targets.items() if target != policy23.AMBIGUITY)
    return dict(votes=len(votes), missed=missed, required_abstentions=sum(
        target == "uncertain" for target in targets.values()),
        **{k: history[k] for k in ("groups", "ambiguous", "scored", "gains", "losses")})


def _boundary(data):
    # The frozen rehearsal rejects missing outputs. Do not treat mismatches as omissions.
    return dict(missing=0, **{k: data[k] for k in
                             ("cases", "stable_matches", "candidate_matches", "changed", "expected")})


def _side(data):
    return dict(metrics=data["rates"], missing=data["missing"], failed=data["failed"])


def _stratum(table):
    # Count omitted/failed outputs across both builds, not distinct affected groups.
    return dict(groups=table["groups"], **{
        field: sum(table[side][field] for side in ("baseline", "candidate"))
        for field in ("missing", "failed")})


def build():
    if digest(gate23.RESULT) != CONTROL_LOCK or digest(compare23.REPORT) != PANEL_LOCK:
        raise ValueError("unreviewed stage 08 or stage 10 receipt")
    history = _historical()
    # Recompute the complete public cut, including disclosure checks, group
    # membership, totals and the no-gain rule. No private ledger or binary is read.
    cut = compare23.public_cut()
    panel23.verify(compare23.REPORT, cut)
    observations = read_json(dryrun23.REHEARSAL)
    shots = lab06.datasets()["saved_projections"]
    synthetic = dict(
        usage=observations["usage"], independent_support=observations["independent_support"],
        executables=read_json(dryrun23.PINS)["executables"], historical=history,
        decoded_response=_boundary(observations["decoded_response"]),
        saved_projection=dict(_boundary(observations["saved_projection"]),
                              variants=sum(r["variant"] is not None for r in shots)),
        skipped=observations["skipped"], saved_also_skips=observations["saved_also_skips"])
    intake = read_json(panel23.REPORT)
    analysis = cut["analysis"]
    overall = analysis["overall"]
    panel = dict(
        as_of=cut["as_of"], status=cut["status"], reason=intake["reason"],
        eligible=cut["eligible"], counts=cut["accounting"]["counts"],
        groups=overall["groups"], representation=cut["representation"],
        gain_proven=cut["gain_proven"], claims_allowed=intake["claims_allowed"],
        live_accuracy=cut["live_accuracy"], baseline=_side(overall["baseline"]),
        candidate=_side(overall["candidate"]), paired=overall["paired"],
        by_stratum={k: _stratum(t) for k, t in analysis["by_stratum"].items()},
        limitations=analysis["reasons"])
    return dict(synthetic=synthetic, panel=panel)
