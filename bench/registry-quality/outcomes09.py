"""Aggregate only the reviewed offline measurements. Never emit observation rows."""
import json

import cohort06
import invariants
import lab06
from compare import ROOT, unique_keys, validate_cases
from snapshot import RELEASES, SUITE, digest

EVIDENCE = ROOT / "docs/evidence/v0.21.0"
VOTES = lab06.HERE / "history/v0.20.0.json"
PROBE = ROOT / "scripts/audit_saved_reports.py"
PREVIOUS = EVIDENCE / "stage07/previous.json"
CANDIDATE = EVIDENCE / "stage07/candidate.json"
INVARIANTS = EVIDENCE / "alpha/invariants.json"
COMPARISON = EVIDENCE / "alpha/comparison.json"
PAIRED = EVIDENCE / "stage06.json"


def _load(path):
    return json.loads(path.read_text(encoding="utf8"), object_pairs_hook=unique_keys)


def _sources(*paths):
    return [p.relative_to(ROOT).as_posix() for p in paths]


def _metric(label, value, unit="cases"):
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError("invalid count")
    return dict(label=label, value=value, unit=unit)


def _check_regressions(votes, comparison, inv, previous, current):
    if digest(VOTES) != RELEASES[lab06.TAG][1] or votes["suite_sha256"] != digest(ROOT / SUITE):
        raise ValueError("incompatible vote fixture")
    validate_cases(votes["cases"], votes["synthetic"])
    counts = votes["synthetic"]
    if (comparison["baseline"] != lab06.TAG or comparison["status"] != "ok"
            or any(comparison[k] for k in ("case_changes", "synthetic_changes", "regressions"))
            or comparison["total"] != len(votes["cases"])
            or comparison["unresolved"] != counts["uncertain_positive"] + counts["uncertain_negative"]):
        raise ValueError("vote comparison changed")
    manifest = invariants.read_manifest()
    cases = [{"id": row["id"], "consumers": dict.fromkeys(row["consumers"], True), "passed": True}
             for row in manifest["cases"]]
    if (inv["manifest_sha256"] != digest(invariants.MANIFEST)
            or inv["saved_probe_sha256"] != digest(PROBE) or inv["suite"] != manifest["suite"]
            or inv["total"] != len(cases) or inv["distinct_scenarios"] != len(cases)
            or inv["generated_variants"] or inv["failed"] or inv["unresolved"]
            or json.dumps(inv["cases"], sort_keys=True) != json.dumps(cases, sort_keys=True)):
        raise ValueError("incomplete invariant receipts")

    # The previous receipt fixes the set of surfaces and the common fixture.
    if digest(PREVIOUS) != "6a3a20099f081af2de86fe729186be3bb8c4b541f57430c0d30d3a35894c8e79":
        raise ValueError("unexpected v0.20.0 parity receipt")
    expected = dict(previous, execution_checked=True, historical_unknown="opaque_uncertain",
                    model=3, no_vote_reason="inconclusive_evidence")
    if json.dumps(current, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError("incompatible parity fixture or missing consumer")


def _regressions():
    comparison, inv, current = map(_load, (COMPARISON, INVARIANTS, CANDIDATE))
    _check_regressions(_load(VOTES), comparison, inv, _load(PREVIOUS), current)
    return dict(
        title="Regression checks", denominator=inv["total"], unit="distinct invariant scenarios",
        fixture_sha256=cohort06.sha256([inv["manifest_sha256"], inv["saved_probe_sha256"],
                                        digest(ROOT / SUITE), current["fixture_sha256"]]),
        sources=_sources(INVARIANTS, invariants.MANIFEST, invariants.LEGACY, PROBE,
                         COMPARISON, VOTES, ROOT / SUITE, PREVIOUS, CANDIDATE),
        metrics={
            "passed": _metric("Invariants passed", sum(r["passed"] for r in inv["cases"]), "scenarios"),
            "failed": _metric("Invariants failed", inv["failed"], "scenarios"),
            "unresolved": _metric("Invariants unresolved", inv["unresolved"], "scenarios"),
            "votes": _metric("Historical vote fixtures", comparison["total"]),
            "votes_unresolved": _metric("Historical votes still uncertain", comparison["unresolved"]),
            "votes_changed": _metric("Votes changed since v0.20.0", len(comparison["case_changes"])),
            "saved_views": _metric("Saved views and exports checked", len(current["saved"]), "views"),
            "loopback": _metric("Local execution and replay checks", len(current["loopback"]), "checks"),
            "leaks": _metric("Redaction leaks observed", current["redaction_leaks"], "leaks"),
        },
        notes=["Invariant scenarios, vote fixtures and client checks have separate denominators.",
               "Passing these checks establishes behavior on fixed inputs only."],
    )


def _check_paired(report):
    # Reconstruct all summaries, including split and family support, without git
    # or either binary. The pinned observations are the only baseline authority.
    if digest(lab06.BASELINE) != "f67f5071f1a581e4de7a63023325fc3bf08327b97096c7dce10457fa2a681521":
        raise ValueError("unexpected historical observations")
    groups, baseline = lab06.datasets(), _load(lab06.BASELINE)
    lab06.validate_baseline(baseline, groups)
    candidate = {
        key: [dict(row["candidate"], id=row["id"], fixture_sha256=row["fixture_sha256"])
              for row in report[key]["transitions"]]
        for key in lab06.SECTIONS
    }
    verified = lab06.paired(groups, baseline, candidate)
    if verified["violations"] or cohort06.sha256(verified) != cohort06.sha256(report):
        raise ValueError("incompatible fixture, unreviewed change or inconsistent observation totals")


def _outcomes():
    report = _load(PAIRED)
    _check_paired(report)
    responses, saved = (report[key] for key in lab06.SECTIONS)
    controls = responses["execution"]["candidate"]
    binary = controls["binary"]
    history = saved["execution"]
    sealed = saved["splits"]["sealed"]["row_weighted"]["candidate"]
    support = sealed["binary"]
    return dict(
        title="Labelled synthetic outcomes", denominator=responses["requested"],
        unit="decoded response controls", fixture_sha256=report["binding"]["cohort_sha256"],
        sources=_sources(PAIRED, lab06.BASELINE, cohort06.MANIFEST,
                         ROOT / lab06.ADAPTER, lab06.HERE / "probe06.py"),
        metrics={
            "present": _metric("Response controls labelled present", binary["present"]),
            "absent": _metric("Response controls labelled absent", binary["absent"]),
            "indeterminate": _metric("Indeterminate controls", sum(controls["matrix"]["indeterminate"].values())),
            "tp": _metric("True positives", binary["tp"]),
            "tn": _metric("True negatives", binary["tn"]),
            "fp": _metric("False positives", binary["fp"]),
            "fn": _metric("False negatives", binary["fn"]),
            "abstained": _metric("Response abstentions", sum(v["uncertain"] for v in controls["matrix"].values())),
            "excluded": _metric("Excluded controls", len(responses["excluded"])),
            "disputed": _metric("Disputed control labels", responses["disputed"]),
            "primary": _metric("Primary saved observations", saved["primary"], "cells"),
            "variants": _metric("Additional saved variants", saved["variants"], "cells"),
            "returned": _metric("Saved results returned including variants", history["candidate"]["returned"], "cells"),
            "saved_excluded": _metric("Excluded saved observations", len(saved["excluded"]), "cells"),
            "saved_disputed": _metric("Disputed saved labels", saved["disputed"], "cells"),
            "mixed_previous": _metric("Conflicting saved results in v0.20.0", history["baseline"]["mixed_rows"]),
            "mixed_current": _metric("Conflicting saved results in candidate", history["candidate"]["mixed_rows"]),
            "sealed_present": _metric("Sealed primary history labelled present", support["present"], "cells"),
            "sealed_absent": _metric("Sealed primary history labelled absent", support["absent"], "cells"),
            "sealed_indeterminate": _metric("Sealed primary history indeterminate",
                                            sum(sealed["matrix"]["indeterminate"].values()), "cells"),
            "sealed_decided": _metric("Sealed decisions on binary labels", support["decided"], "cells"),
            "sealed_gap": _metric("Sealed binary labels without a decision",
                                  support["eligible"] - support["decided"], "cells"),
            "live_accuracy": _metric("Live accuracy", None, "percent"),
        },
        notes=[
            "Synthetic membership labels were fixed before measurement and checked by automated reviewers. "
            "There was no independent human adjudication.",
            "Response controls and saved observations share sources. Do not add their counts. "
            "Conflicts include reversed variants. Their resolution means abstention.",
            "The sealed split has one synthetic source per family. Its primary cells exclude variants. "
            "Neither split estimates accuracy on public sites.",
        ],
    )


def sections():
    return {"regressions": _regressions(), "outcomes": _outcomes()}
