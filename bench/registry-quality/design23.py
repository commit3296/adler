"""Stage 09. Frozen volunteer panel design and pre-outcome support checks."""
from collections import Counter
import json
from math import ceil
from statistics import NormalDist

import baseline23 as base
from compare import unique_keys
from provenance import digest
from review22 import canonical

STRATA = ("ranked", "unranked_tag_gap", "unranked_tagged")
REFERENCES = ("present", "absent", "indeterminate")
MIN_CELL = 10
CONFIDENCE = 0.95
POWER = 0.80


def population():
    """Bind both eligibility and rank/tag attributes to the stage 01 revision."""
    receipt = base.read_json(base.RECEIPT)
    revisions = base.baseline_population()
    base.verify(base.cohort(revisions, revisions), receipt["scopes"]["ceiling"])

    def pinned(name):
        path = "adler-core/data/" + name
        blob = base.pinned_blob(path)
        if digest(blob) != receipt["inputs"][path]:
            raise ValueError("stale sampling frame")
        return json.loads(blob, object_pairs_hook=unique_keys)

    frame = {}
    for name, ledger in base.LEDGERS.items():
        for site, row in zip(pinned(name)["sites"], pinned(ledger)["rows"], strict=True):
            key = row["id"]
            if key not in revisions:
                continue
            if key in frame or site["name"] != row["name"] or row["rule_revision"] != revisions[key]:
                raise ValueError("ambiguous sampling stratum")
            if "popularity" in site:
                stratum = "ranked"
            elif base.tags22.descriptive(site):
                stratum = "unranked_tagged"
            else:
                stratum = "unranked_tag_gap"
            frame[key] = (revisions[key], stratum)
    if frame.keys() != revisions.keys():
        raise ValueError("incomplete sampling frame")
    return frame


def _endpoint(reference, bound, margin, alternative, discordance):
    # D is candidate minus baseline on a paired binary indicator.
    # E[D²] is the probability of discordance. Plan for a two-sided CI.
    z = NormalDist().inv_cdf
    variance = discordance - alternative ** 2
    n = ceil((z((1 + CONFIDENCE) / 2) + z(POWER)) ** 2 * variance / (alternative - margin) ** 2)
    return dict(reference=reference, bound=bound, margin=margin, alternative=alternative,
                discordance=discordance, minimum_groups=n)


def endpoints():
    return dict(recall=_endpoint("present", "lower_above", .02, .08, .12),
                false_positive_rate=_endpoint("absent", "upper_below", .02, 0, .02),
                decision_coverage=_endpoint("binary", "lower_above", -.03, 0, .05))


def build():
    frame = population()
    revisions = {k: revision for k, (revision, _) in frame.items()}
    strata = {name: base.cohort(revisions, [k for k, (_, s) in frame.items() if s == name])
              for name in STRATA}
    return dict(source=base.SOURCE, eligible=len(frame), strata=strata,
                strata_rule="Rank first. Among unranked IDs, a gap means zero non-source tags.",
                recruitment="Invite across all strata, including unranked IDs with tag gaps.",
                selection="Lowest SHA256 of canonical [stage09, id] per resolved blind component, then id.",
                weights="One unit per selected component. No extrapolation beyond this volunteer panel.",
                minimum_per_stratum_per_binary_reference=MIN_CELL,
                primary="recall", delta="candidate minus baseline", endpoints=endpoints(),
                confidence=CONFIDENCE, marginal_power=POWER,
                planning="Paired normal approximation. Assumed discordance and effects are design inputs.",
                limitations="No joint or stratum power guarantee. Eligible IDs need not be independent.",
                inference="Paired 95% intervals by source component. Sparse or degenerate results block claims.",
                stratum_guardrails=dict(recall_lower_above=-.03, false_positive_rate_upper_below=.02,
                                        decision_coverage_lower_above=-.03))


def select(rows):
    """IDs must be assigned before review. Never select by outcome, answerability or label."""
    chosen, seen, owners = {}, set(), {}
    for row in rows:
        if any(not isinstance(row.get(k), str) or not row[k].strip() for k in ("site", "group", "id")):
            raise ValueError("missing panel identity")
        key, group = row["id"], row["group"]
        if owners.setdefault(row["site"], group) != group:
            raise ValueError("one site cannot supply independent groups")
        if key in seen or row.get("reference") not in REFERENCES:
            raise ValueError("duplicate or unresolved panel item")
        seen.add(key)
        rank = (digest(canonical(["stage09", key])), key)
        if group not in chosen or rank < chosen[group][0]:
            chosen[group] = rank, row
    return [chosen[group][1] for group in sorted(chosen)]


def support(rows):
    """Private counts before suppression. Adequate size alone never authorizes a claim."""
    frame = population()
    rows = list(rows)
    selected = select(rows)
    if any(row["site"] not in frame for row in rows):
        raise ValueError("ineligible site in panel")
    cells = {s: dict.fromkeys(REFERENCES, 0) for s in STRATA}
    counts = Counter()
    for row in selected:
        reference = row["reference"]
        cells[frame[row["site"]][1]][reference] += 1
        counts[reference] += 1
    counts["binary"] = counts["present"] + counts["absent"]
    reasons = [name + "_underpowered" for name, endpoint in endpoints().items()
               if counts[endpoint["reference"]] < endpoint["minimum_groups"]]
    if any(cell[r] < MIN_CELL for cell in cells.values() for r in ("present", "absent")):
        reasons.append("insufficient_stratum_support")
    return dict(sufficient=not reasons, groups=len(selected), reasons=reasons,
                by_stratum=cells, **{k: counts[k] for k in REFERENCES})
