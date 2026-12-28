# Offline registry and vote checks

The metadata audit counts fields in the two input files. The merge audit
checks the catalog that reaches users. The synthetic suite records how
the vote aggregator handles artificial inputs. These checks make no
external requests and cannot estimate live accuracy.

## Reproduce CI locally

Use Python 3.11 or later, Git with the release tags and objects for
v0.16.0 through v0.19.0, and the repository Rust toolchain with cached
locked dependencies. Run from the repository root after building the Web UI.

```sh
set -e
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
python3 -m unittest discover -s bench -p 'test_analyze.py'
python3 -m unittest discover -s bench/registry-quality
cargo build --locked --offline -p adler-cli
target/debug/adler --list-sites > "$work/default"
target/debug/adler --list-sites --nsfw > "$work/enabled"
target/debug/adler --list-sites --no-wmn > "$work/base"
python3 bench/registry-quality/merge_audit.py --check \
  --listing "$work/default" --enabled-listing "$work/enabled" --base-listing "$work/base"
q=bench/registry-quality
python3 "$q/snapshot.py" --receipt "$work/receipt.json" > "$work/current.json"
python3 "$q/snapshot.py" > "$work/repeat.json"
cmp "$work/current.json" "$work/repeat.json"
python3 "$q/compare.py" "$q/history/v0.19.0.json" "$work/current.json" \
  --reviewed-inputs "$q/input_review.json"
python3 "$q/invariants.py" target/debug/adler
python3 scripts/audit_history_compat.py target/debug/adler --check
```

### Check the invariant suite

The [invariants-v1 manifest](invariants-v1.json) contains 18 scenarios.
Ten group the 13 assertions from the [saved report probe](../../scripts/audit_saved_reports.py)
by user-visible behavior. Two invoke exact Rust test names for repeated IDs
and cancellation. Six feed synthetic registry rows into the metadata reader.
The CLI and MCP use temporary fixtures. Web requests stay on loopback.

A missing assertion, missing Rust test, failed command or rejected metadata
expectation fails CI. Failed commands produce no valid measurement. Report
missing runs as unknown. A complete run reports failed and unresolved counts
separately, with one count per scenario even when several consumers share
it. The independent [compatibility probe](../../scripts/audit_history_compat.py)
also checks old schemas, missing times, contradictory summaries, report
revisions, confidence labels and cache scope. Keep its historical
`--baseline` expectations separate from `--check`.

Changes to the manifest require a reviewed digest update in CI. Keep new
cohorts separate from votes-v1 and record generated variants separately
from distinct scenarios. Neither suite supports a live accuracy claim.

### Review metadata coverage

Run `python3 bench/registry-quality/merge_audit.py --table` to regenerate
the [current metadata table](../../docs/v0.19.0-registry.md#stage-7-metadata-coverage-unreleased).
The Python tests compare this table with the bundled data. Update only
the current section when a denominator changes. The historical release
audit stays fixed.

### Review catalog changes

`merge_audit.py` without arguments prints aggregate counts and proposed
fingerprints. With `--check`, compare all three actual name lists against
the independent model and [reviewed fingerprints](merge_review.json).
Names are sorted with multiplicity before hashing. The review also covers
overlap pairs and templates, disabled reasons, disabled winners and
canonical references. An unchanged total can conceal a substitution.

When a check fails, inspect the source diff, account for the affected
rows and explain each policy decision in the [registry review](../../docs/v0.19.0-registry.md).
After reviewing the CLI lists, update the manifest from the report's
`review` object. Never accept a missing or disabled canonical target.
Resolve conflicting restrictions in the data so that the base-only
catalog also protects them. The Rust loader additionally carries the
stricter label at merge time.

### Interpret synthetic comparisons

The 12 cases in [votes-v1](../../adler-core/src/synthetic_quality.rs)
have stable IDs and independent labels. Each case records its observed
verdict. Comparison checks both IDs and counters. Even an improvement
requires review. Input digest changes are reported separately from
metadata deltas. A digest can change while aggregate counts stay equal.

| Exit | Meaning |
| --- | --- |
| 0 | Comparable reports with no changed cases or increased error counts |
| 1 | A guarded count increased, a case verdict changed or input review is missing |
| 2 | Invalid input, missing provenance or inconsistent accounting |
| 3 | Different measurement code, case support or class sizes |

Reports for a working tree require its Cargo version, a null release
commit and the hashes of both local registry files. A release must match
the local tag's commit and both tagged blobs. CI also pins the reviewed
baseline file digest. Generation and import recompute every metadata field
from the same source bytes used for the digests. Changing both file and
total counters cannot bypass that check. Input differences require explicit
review even when all totals agree. Review the row diff, restrictions and
membership first, then update [input_review.json](input_review.json) with
the reviewed current digests. A mismatched review file is invalid.

Use a trusted checkout. A matching input hash alone
does not establish who produced an imported report.

## Replay v0.19.0 with its historical harness

```sh
q=bench/registry-quality
python3 "$q/snapshot.py" --replay v0.19.0 --receipt replay-receipt.json > replay.json
cmp replay.json "$q/history/v0.19.0.json"
```

This mode extracts the pinned v0.19.0 commit without replacing the
historical harness. It runs the archived Python and Rust measurement
twice in one disposable checkout, comparing each payload byte for byte
with the [reviewed artifact](history/v0.19.0.json). Cargo runs offline
and needs cached release dependencies. The first run uses a fresh target
directory. The second can reuse the compilation.

The [recorded receipt](history/receipts/v0.19.0.json) describes the local
replay environment. Python, Rust, Cargo and target may differ on another
machine. They remain outside the canonical report. Receipts also identify
the source and harness commits, script and lockfile digests, default feature
selection, suite, case IDs and input files. For working-tree runs the commit
is a base revision. A dirty receipt requires the local changes to reproduce.

## Compare releases with a common harness

```sh
python3 bench/registry-quality/snapshot.py --tag v0.18.0 > before.json
cmp before.json bench/registry-quality/history/v0.18.0.json
```

The command extracts the tag into a temporary directory, installs the
current test module and compiles that release with its own lockfile and
isolated build directory. The original working tree stays in place.
The release dependencies must already be cached.

The [v0.18.0 baseline](history/v0.18.0.json) was rebuilt with case IDs.
The published aggregate-only file cannot substitute for it. The existing
[v0.16.0](history/v0.16.0.json) and [v0.17.0](history/v0.17.0.json)
reports can still be compared with each other under the original suite.
After a measurement code change, regenerate both sides with the same
suite and metadata script. Review the per-case differences before
updating the baseline and its SHA-256 in CI.

## Read the counts

The metadata denominator includes disabled and overlapping entries.
A source tag describes attribution. Neither a tag, a file timestamp nor
a sample value establishes verification. See the
[measurement review](../../docs/v0.19.0-measurement.md) for denominators
and the [legacy scoring contract](../README.md#scoring-saved-results-offline)
for missing results, abstentions, timing and cohort coverage.
