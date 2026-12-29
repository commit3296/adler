"""Publish only aggregate counts from the reviewed stage 10 comparison."""
import json

import cohort06
import freeze22
import historical22
import invariants
import stage10
from compare import ROOT
from merge_audit import read_json
from snapshot import digest

EVIDENCE = ROOT / "docs/evidence/v0.22.0"
RECEIPTS = (EVIDENCE / "stage01/baseline.json", stage10.PAIRS, stage10.TABLES,
            *(EVIDENCE / "stage09" / f"{key}.json"
              for key in ("freeze", "review", "disagreements", "first-use")))
HERE = ROOT / "bench/registry-quality"
TABLE_LOCK = "324a7a935060479b5943c837f29608349b9c47090cc07fb28d34218da1449f3b"


def _verified():
    if digest(stage10.PAIRS) != stage10.LOCK or digest(stage10.TABLES) != TABLE_LOCK:
        raise ValueError("stage 10 comparison receipts changed")
    # Recompute all cells and validate the review and first-use chain, without
    # invoking either executable. Never forward row data to the public report.
    report = stage10.tables(read_json(stage10.PAIRS))
    encoded = json.dumps(report, sort_keys=True, indent=1, allow_nan=False) + "\n"
    if encoded.encode() != stage10.TABLES.read_bytes():
        raise ValueError("stage 10 receipts disagree with the reconstructed comparison")
    return report


def _sources(*extra):
    return [p.relative_to(ROOT).as_posix() for p in (*RECEIPTS, *extra)]


def _metric(label, value, unit="cases"):
    return dict(label=label, value=value, unit=unit)


def _percent(label, rate):
    # Refuse a new fractional percentage until the rounding policy is reviewed.
    n, d = rate["numerator"], rate["denominator"]
    if d and (100 * n) % d:
        raise ValueError("fractional percentage needs review")
    return _metric(label, (100 * n) // d if d else None, "percent")


def _regressions(report):
    votes, checks, decoded, saved = (report["suites"][k]["overall"] for k in
                                     ("votes", "invariants", "response_controls", "saved_projections"))
    v = votes["candidate"]
    sealed = report["sealed_saved_without_variants"]
    return dict(
        suite="stage10-historical-v1", title="Historical regression checks",
        denominator=checks["cases"], unit="distinct invariant scenarios",
        sources=_sources(historical22.VOTES, invariants.LEGACY, invariants.MANIFEST,
                         cohort06.MANIFEST, ROOT / historical22.SUITE, ROOT / historical22.PROBE),
        metrics={
            "passed": _metric("Invariants passed on both builds", checks["candidate"]["states"]["returned"], "scenarios"),
            "votes": _metric("Labelled historical votes", votes["cases"], "votes"),
            "vote_inputs": _metric("Distinct vote inputs", votes["parents"], "arrays"),
            "vote_fp": _metric("Historical false positives", v["fp"], "votes"),
            "vote_fn": _metric("Historical false negatives", v["fn"], "votes"),
            "vote_abstentions": _metric("Intentional abstentions", v["abstentions"], "votes"),
            "decoded": _metric("Decoded controls", decoded["cases"]),
            "saved": _metric("Saved projections including variants", saved["cases"]),
            "mixed": _metric("Mixed saved verdicts", saved["candidate"]["mixed"]),
            "sealed": _metric("Sealed saved subset without variants", sealed["cases"]),
            "sealed_correct": _metric("Correct required decisions in the subset", sealed["candidate"]["required_correct"]),
            "sealed_abstentions": _metric("Correct abstentions in the subset", sealed["candidate"]["correct_abstentions"]),
        },
        notes=[
            f"Both builds returned the same decisions. The baseline used v0.21.0 at {report['baseline']} "
            f"and the candidate used {report['candidate_source']}.",
            "Counts apply separately to each build. Invariants check behavior without assigning a verdict. "
            "The vote labels share inputs. Decoded controls and saved projections share fictional directories.",
        ])


def _outcomes(report):
    primary, saved, faults = (report["suites"][k]["overall"] for k in ("primary", "saved", "accounting"))
    side = primary["candidate"]
    rates = side["rates"]
    return dict(
        suite="stage10-synthetic-v1", title="Paired synthetic decisions",
        denominator=primary["cases"], unit="synthetic primary observations",
        fixture_sha256=report["freeze"]["freeze_sha256"],
        sources=_sources(*(HERE / name for name in freeze22.INPUTS)),
        metrics={
            "parents": _metric("Independent source groups", primary["parents"], "fictional directories"),
            "present": _metric("Known positives", side["present"]),
            "absent": _metric("Known negatives", side["absent"]),
            "indeterminate": _metric("Indeterminate labels", primary["cases"] - side["present"] - side["absent"]),
            "tp": _metric("True positives", side["tp"]),
            "tn": _metric("True negatives", side["tn"]),
            "fp": _metric("False positives", side["fp"]),
            "fn": _metric("False negatives", side["fn"]),
            "required": _metric("Required definite answers", side["required_decisions"]),
            "correct": _metric("Correct required answers", side["required_correct"]),
            "abstentions": _metric("Required abstentions", side["required_abstentions"]),
            "violations": _metric("Abstention violations", side["abstention_violations"]),
            "precision": _percent("Precision", rates["precision"]),
            "recall": _percent("Recall across all known positives", rates["recall"]),
            "false_positive_rate": _percent("False positive rate", rates["false_positive_rate"]),
            "coverage": _percent("Decision coverage across binary labels", rates["decision_coverage"]),
            "decided_accuracy": _percent("Accuracy among definite answers", rates["decided_accuracy"]),
            "gains": _metric("Correct required decisions gained", primary["paired"]["gains"]),
            "losses": _metric("Correct required decisions lost", primary["paired"]["losses"]),
            "saved": _metric("Saved compatibility checks", saved["cases"], "variants"),
            "empty": _metric("Empty projections returned", saved["candidate"]["empty"], "variants"),
            "missing": _metric("Injected missing replies detected", faults["candidate"]["states"]["missing"], "replies"),
            "live_accuracy": _metric("Accuracy on public sites", None, "percent"),
            "accuracy_gain": _metric("Accuracy gain on public sites", None, "percentage points"),
        },
        notes=[
            "Both builds had the same results. Coverage includes all 80 binary labels, including 20 with "
            "withheld evidence. Ten of the 40 known positives required abstention.",
            "All pending replies used HTTP 202. The splits share seven rule shapes. Automated review "
            "and prior inspection limit this set to regression testing.",
            "Saved variants and dropped replies reuse primary inputs. Keep these counts separate. "
            "Accuracy on public sites was never measured. An accuracy gain remains unproven.",
        ])


def sections():
    report = _verified()
    return dict(regressions=_regressions(report), outcomes=_outcomes(report))
