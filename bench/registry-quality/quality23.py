"""Generate and verify the pre-release v0.23 aggregate download and its Markdown view."""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile

import baseline23
import catalog23
import outcomes23
from compare import ROOT, unique_keys
from provenance import digest
from snapshot import digest as file_digest

TAG = "v0.23.0"
PREVIEW = ROOT / "docs/evidence" / TAG / (TAG + "-preview.json")
PAGE = ROOT / "docs" / (TAG + "-stage11.md")
LOCK = "ebea7a6855a8047a3f7fb708485550032f45145869cac5fe629d97c17589290e"
COMMANDS = (
    "adler --coverage en --top 50",
    "adler --coverage ru --top 50",
    "adler --coverage --format json --top 50",
    "adler --coverage --format json --no-wmn --top 50",
)


def render(report):
    return (json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def build():
    sections = {**catalog23.build(), **outcomes23.build()}
    panel = sections["panel"]
    if (panel["eligible"] != sections["ledger"]["ceiling"] or panel["claims_allowed"]
            or panel["gain_proven"] or panel["status"] != "insufficient_evidence"):
        raise ValueError("unexpected panel population or unsupported claim")
    sources = {path.relative_to(ROOT).as_posix(): file_digest(path)
               for path in (*catalog23.RECEIPTS, *outcomes23.RECEIPTS)}
    return dict(schema_version=3, tag=TAG, status="preview", reviewed_at=panel["as_of"],
                revision=baseline23.SOURCE, revision_role="base_of_local_working_tree",
                fallback=dict(tag="v0.22.0", schema_version=2,
                              sha256="9373fee57a3ce0430e8271132cf3319f93355ba05bc3dfc6bf5d41a35eed8667"),
                sources=sources, sections=sections)


def markdown(report):
    sections = report["sections"]
    ledger, scope = sections["ledger"], sections["scope"]
    meta, synthetic, panel = sections["metadata"], sections["synthetic"], sections["panel"]
    raw, default, ceiling = (meta[key] for key in ("raw", "default", "ceiling"))
    controls, saved = synthetic["decoded_response"], synthetic["saved_projection"]
    history, counts = synthetic["historical"], panel["counts"]

    def metric(name, label):
        def side(key):
            rate = panel[key]["metrics"][name]
            value = "Unavailable" if rate["value"] is None else str(rate["value"])
            return f'{value} ({rate["numerator"]}/{rate["denominator"]})'
        pair = panel["paired"][name]
        if any(pair[k] is not None for k in ("delta", "lower", "upper")):
            raise ValueError("unexpected estimate for an empty panel")
        return f'| {label} | {side("baseline")} | {side("candidate")} | Unavailable |'

    return f"""# Adler {report['tag']} quality preview

Reviewed {report['reviewed_at']}. The local candidate is based on
`{report['revision']}`. The [download](evidence/{report['tag']}/{report['tag']}-preview.json)
uses schema {report['schema_version']}. The stable report remains {report['fallback']['tag']}.

**Real-world accuracy is unknown.** The review identified the origin of
{meta['applied']} more entries. Search rules and filter membership stayed the same.
The independent panel has no observations.

## Catalog and coverage

| Population | Entries |
| --- | ---: |
| Raw registry rows | {ledger['raw']:,} |
| Overlaps removed | {ledger['overlap']:,} |
| Disabled | {ledger['disabled']:,} |
| Restricted by default | {ledger['restricted']:,} |
| Combined default | {ledger['combined']:,} |
| Without dated validation, across all raw rows | {ledger['validation_unknown']:,} |

| Default view | Listed | Blocked | Ceiling | Ranked | Ceiling at top 50 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Combined | {ledger['combined']:,} | {ledger['blocked']:,} | {ledger['ceiling']:,} | {scope['ranked']} | {scope['ranked_ceiling']} |
| Base | {ledger['base']:,} | {scope['base_blocked']:,} | {scope['base_ceiling']:,} | {scope['base_ranked']} | {scope['base_ranked_ceiling']} |

The ceiling is the maximum remaining before input checks. A rank cutoff
excludes {scope['unranked']:,} unranked entries in the combined view. The review
checked {scope['selection_checks']} selections. In {scope['blocked_tag_filters']} single-tag selections every match
was blocked. Custom catalogs have unknown lineage.

## Reviewed metadata

| Scope | Rows | Unknown origin before | Unknown origin now | No non-source tag | No topic |
| --- | ---: | ---: | ---: | ---: | ---: |
| Raw | {raw['rows']:,} | {raw['unknown_before']} | {raw['unknown_after']} | {raw['without_non_source']} | {raw['without_topic']:,} |
| Combined default | {default['rows']:,} | {default['unknown_before']} | {default['unknown_after']} | {default['without_non_source']} | {default['without_topic']:,} |
| Within ceiling | {ceiling['rows']:,} | {ceiling['unknown_before']} | {ceiling['unknown_after']} | {ceiling['without_non_source']} | {ceiling['without_topic']:,} |

The review separately credits {meta['awaiting_maintainer']} traced imports awaiting maintainer
approval. That leaves {raw['unresolved_origin']} unresolved origins in the review queue.
Of {raw['open']} open entries, {ceiling['open']} fall within the combined ceiling.
The {meta['applied']} corrected entries still lack a non-source tag, so {meta['full_closures']} entries
left the queue. A topic is a narrower category than a non-source tag.

## Fictional regression checks

| Boundary | Cases | Stable matches | Local matches | Changed | Missing |
| --- | ---: | ---: | ---: | ---: | ---: |
| Decoded responses | {controls['cases']} | {controls['stable_matches']} | {controls['candidate_matches']} | {controls['changed']} | {controls['missing']} |
| Saved verdicts | {saved['cases']} | {saved['stable_matches']} | {saved['candidate_matches']} | {saved['changed']} | {saved['missing']} |

Saved cases include {saved['variants']} related variants and skip signal evaluation.
Neither check exercises live transport. In a separate historical test,
{history['votes']} labels describe {history['groups']} distinct inputs. The {history['ambiguous']} conflicting groups
are excluded from scoring. Of the {history['scored']} scored groups, {history['missed']} missed the target.
These suites contribute {synthetic['independent_support']} independent observations.

## Independent panel

Intake has not opened. The panel represents {counts['represented']} of {panel['eligible']:,} eligible IDs.
There were {counts['invited']} invitations, {counts['offered']} offers, {counts['accepted']} accepted cases, {counts['withdrawn']} withdrawals,
{counts['excluded']} exclusions and {counts['disputed']} disputes. With {panel['groups']} independent groups,
the comparison cannot establish a gain. Missing outputs total
{panel['baseline']['missing']} for stable and {panel['candidate']['missing']} for the candidate. Failures total
{panel['baseline']['failed']} and {panel['candidate']['failed']} respectively.

| Metric | Stable | Candidate | Difference and 95% interval |
| --- | ---: | ---: | ---: |
{metric("precision", "Precision")}
{metric("recall", "Recall")}
{metric("false_positive_rate", "False positive rate")}
{metric("decision_coverage", "Decision coverage")}
{metric("conditional_error", "Error among decisions")}

Each fraction shows the numerator and denominator. A zero denominator
leaves the estimate undefined. The JSON preserves these values as `null`.

## Check coverage offline

```sh
{chr(10).join(COMMANDS)}
```

The English and Russian examples use the combined catalog. The last
command uses the base catalog. Both versions support these commands.
The candidate emits coverage schema 2. The previous release emits schema 1.
""".encode()


def verify(report, archived, page):
    # Compare bytes as well as parsed values so true cannot substitute for 1.
    if digest(archived) != LOCK or render(report) != archived:
        raise ValueError("unreviewed quality data or stale preview")
    if markdown(report) != page:
        raise ValueError("Markdown does not match the reviewed data")


def examples(report, binary, schema):
    sections = report["sections"]
    scope, ledger = sections["scope"], sections["ledger"]
    binary = binary.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        output = [subprocess.check_output([binary, *shlex.split(command)[1:]], cwd=tmp,
                  env=dict(PATH=os.defpath, HOME=tmp, XDG_CACHE_HOME=tmp, XDG_CONFIG_HOME=tmp),
                  timeout=30, text=True) for command in COMMANDS]
    for body, listed, maximum, offline in (
        (output[0], "Listed", "Ceiling before username checks", "No sites contacted."),
        (output[1], "В выборке", "Максимум до проверки никнейма", "Запросы к сайтам не выполнялись."),
    ):
        lines = body.splitlines()
        if not {f"{listed}  {scope['ranked']}", f"{maximum}  {scope['ranked_ceiling']}", offline} <= set(lines):
            raise ValueError("coverage example mismatch")
    for raw, catalog, prefix in ((output[2], "combined", ""), (output[3], "base", "base_")):
        actual = json.loads(raw, object_pairs_hook=unique_keys)
        ranked = scope[prefix + "ranked"]
        ceiling = scope[prefix + "ranked_ceiling"]
        expected = dict(schema_version=schema, catalog=catalog, listed=ranked,
                        eligible_ceiling=ceiling, policy_blocked=ranked - ceiling)
        if schema == 2:
            expected.update(top=50, ranked=ranked, unranked=ledger[catalog] - ranked,
                            above_top=0, state="partial")
        if render({key: actual[key] for key in expected}) != render(expected):
            raise ValueError("coverage JSON mismatch")


def check_docs(report, docs):
    draft = docs / "scripts/preview-023"
    for source in (PREVIEW, PAGE):
        if (draft / source.name).read_bytes() != source.read_bytes():
            raise ValueError("documentation preview differs from main repository")
    fallback = report["fallback"]
    path = docs / "public/quality" / (fallback["tag"] + ".json")
    if file_digest(path) != fallback["sha256"] or (path.parent / PREVIEW.name).exists():
        raise ValueError("missing stable fallback or premature public draft")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--markdown", action="store_true")
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--stable", type=Path)
    parser.add_argument("--docs", type=Path)
    args = parser.parse_args()
    report = build()
    verify(report, PREVIEW.read_bytes(), PAGE.read_bytes())
    if args.candidate:
        examples(report, args.candidate, 2)
    if args.stable:
        if file_digest(args.stable) != report["sections"]["synthetic"]["executables"]["stable"]:
            raise ValueError("unexpected stable executable")
        examples(report, args.stable, 1)
    if args.docs:
        check_docs(report, args.docs)
    if args.check:
        print(LOCK)
    else:
        sys.stdout.buffer.write(markdown(report) if args.markdown else render(report))


if __name__ == "__main__":
    main()
