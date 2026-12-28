# Offline registry and vote checks

The metadata audit counts fields in the two input files. The merge audit
checks the catalog that reaches users. The synthetic suite records how
the vote aggregator handles artificial inputs. These checks make no
external requests and cannot estimate live accuracy.

## Reproduce CI locally

Use Python 3.11 or later, Git with the release tags and objects for
v0.16.0 through v0.20.0, and the repository Rust toolchain with cached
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
python3 bench/registry-quality/provenance.py
python3 bench/registry-quality/review21.py --as-of 2026-12-28
python3 bench/registry-quality/merge_audit.py --check \
  --listing "$work/default" --enabled-listing "$work/enabled" --base-listing "$work/base"
q=bench/registry-quality
python3 "$q/snapshot.py" --receipt "$work/receipt.json" > "$work/current.json"
python3 "$q/snapshot.py" > "$work/repeat.json"
cmp "$work/current.json" "$work/repeat.json"
python3 "$q/compare.py" "$q/history/v0.20.0.json" "$work/current.json" \
  --reviewed-inputs "$q/input_review.json"
python3 "$q/invariants.py" target/debug/adler
python3 scripts/audit_history_compat.py target/debug/adler --check
python3 scripts/audit_report_order.py target/debug/adler --check
python3 scripts/audit_result_integrity.py target/debug/adler --check
```

### Reproduce the stage 06 comparison

Use a default host build with the Web assets already built. The commands
require the local v0.20.0 tag and cached Cargo dependencies. Run the
historical replay when reviewing the baseline. It builds in a temporary
directory and verifies all frozen observations. CI runs the candidate
and compares the full JSON including every paired transition.

```sh
(
  set -e
  report=$(mktemp)
  trap 'rm -f "$report"' EXIT
  python3 bench/registry-quality/lab06.py --replay
  python3 bench/registry-quality/lab06.py > "$report"
  cmp docs/evidence/v0.21.0/stage06.json "$report"
)
```

The [stage 06 report](../../docs/v0.21.0-stage06.md) separates 30 decoded
response controls from 180 saved cases and 40 related variants. Review
source lineage, eligibility, denominators and every changed reason before
updating a pinned result. A missing observation or failed run blocks CI.

### Check uncertainty across clients

Run the [stage 07 probe](../../docs/v0.21.0-stage07.md) from the repository
root. Set `previous` to the path of a v0.20.0 binary for the paired checks.

```sh
python3 scripts/audit_parity.py target/debug/adler
python3 scripts/audit_parity.py "$previous" --previous
python3 scripts/audit_history_compat.py "$previous" --previous
python3 scripts/audit_rollback.py "$previous" target/debug/adler
```

### Check the invariant suite

The [v2 manifest](invariants-v2.json) preserves the 18 original scenarios
from [v1](invariants-v1.json). It pins the denominator, label sources,
input digests, typed rejections and expected consumers.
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

### Regenerate and review row provenance

[provenance.py](provenance.py) reads the reviewed registry sources and
[provenance review](provenance_review.json). It checks every legacy name
against commit `87049b5` and verifies [input digests](input_review.json)
and [membership decisions](merge_review.json). The default command rebuilds
all four products in memory and compares the exact bytes to the checkout.
For an intentional change, inspect the three lists first and review changes
to both sets of digests. Generate a candidate into a fresh directory.

```sh
candidate=$(mktemp -d)
python3 bench/registry-quality/provenance.py --generate-to "$candidate"
for file in sites.json sites_wmn.json sites.provenance.json sites_wmn.provenance.json
do
    diff -u "adler-core/data/$file" "$candidate/$file"
done
```

Each ledger line contains one row, with no profile URLs or example names
from the detection rules. Review every changed ID and revision before
copying the two candidate ledgers to `adler-core/data/`. Retain source file
order, license boundaries and attribution from [NOTICE](../../NOTICE.md).
The base ledger is MIT, the supplementary ledger is CC BY-SA 4.0. The
generated `sites.json` and `sites_wmn.json` keep their original wire format.
Adler reads the ledgers only on request through
[`adler_core::provenance::Ledger::bundled`](../../adler-core/src/registry/provenance.rs).
Use the appropriate source and `by_name` for migration. A custom file has
no implicit association with any bundled ID.

- IDs are the source prefix and the first 24 hexadecimal digits of SHA-256
  over the lowercased original display name in UTF-8. Hash collisions,
  missing legacy IDs and ambiguous aliases fail generation. For a rename add
  the new name under `aliases` in its own source file map. Its value is the
  list of historical names in chronological order, oldest first. Keep
  disabled entries for retired legacy names. A case-only change resolves
  automatically. Names shared between the two inputs remain independent.
- The rule revision hashes canonical JSON of the rule and inherited
  template. It excludes the display name, example accounts, popularity,
  disabled reason, mirror and upstream attribution. A change to visibility
  or the disabled flag changes the revision. Only explicit `source:*` tags
  supply attribution. A null upstream is unknown. A mirror appears as
  `mirror_of`. An overlap has one or more winner IDs, while an annotated
  duplicate retains its own ID and a canonical target.
- `maintenance` and `validation` are separate maps keyed by ID. Values use
  `date` in YYYY-MM-DD and `evidence_sha256` for a nonempty, reviewed
  `bench/registry-quality/evidence/<sha256>.md` note. Validation also
  requires a matching `rule_revision` and exclusive `expires` date. Move
  superseded claims into review history before changing the rule.
  Omitted claims mean unknown. Record only non-sensitive evidence suitable
  for a public repository. A digest checks file integrity. Human reviewers
  must assess its content and relevance.
- Use `--as-of YYYY-MM-DD` for reproducible age counts. Default is today
  in UTC. Expired evidence stays visible in the ledger and is counted
  separately from current and unknown evidence. Package date never supplies
  validation. The historical metadata suite still measures raw source files.

At the initial migration 2,575 input rows yield 2,311 retained rows,
2,246 enabled and 2,205 visible by default. Base-only visibility is 1,821.
The 264 exclusions include 74 name-only, 51 URL-only and 139 combined
overlaps. Eleven enabled supplemental rows lose to disabled base names.
All 2,575 validation dates are unknown.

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

## Replay v0.20.0 with its historical harness

```sh
q=bench/registry-quality
python3 "$q/snapshot.py" --replay v0.20.0 --receipt replay-receipt.json > replay.json
cmp replay.json "$q/history/v0.20.0.json"
```

The same command supports v0.19.0 by substituting its tag and file name.
This mode extracts the pinned v0.20.0 commit without replacing the
historical harness. It runs the archived Python and Rust measurement
twice in one disposable checkout, comparing each payload byte for byte
with the [reviewed artifact](history/v0.20.0.json). Cargo runs offline
and needs cached release dependencies. The first run uses a fresh target
directory. The second can reuse the compilation.

The [recorded receipt](history/receipts/v0.20.0.json) describes the local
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

### Build the aggregate v0.21 report

The [preview](../../docs/evidence/v0.21.0/v0.21.0-preview.json) records
its exact source revision. Use Python 3.11+ from the repository root.
All inputs are local. The command rejects dirty report inputs. Redirect
the output outside the checkout.

```sh
python3 bench/registry-quality/quality09.py --check
rev=$(python3 -c 'import json; print(json.load(open("docs/evidence/v0.21.0/v0.21.0-preview.json"))["revision"])')
tmp=$(mktemp -d)
git clone --quiet --local . "$tmp/source"
git -C "$tmp/source" checkout --quiet --detach "$rev"
python3 "$tmp/source/bench/registry-quality/quality09.py" --preview > "$tmp/preview.json"
cmp docs/evidence/v0.21.0/v0.21.0-preview.json "$tmp/preview.json"
```

For the stable download use a clean checkout at the actual `v0.21.0`
tag, with the workspace version already updated. Run the following in
that checkout after the tag exists.

```sh
tmp=$(mktemp -d)
PYTHONHASHSEED=1 python3 bench/registry-quality/quality09.py --release > "$tmp/v0.21.0.json"
PYTHONHASHSEED=2 python3 bench/registry-quality/quality09.py --release > "$tmp/repeat.json"
cmp "$tmp/v0.21.0.json" "$tmp/repeat.json"
shasum -a 256 "$tmp/v0.21.0.json" "$tmp/repeat.json"
```

The generator refuses release mode if the workspace version or tag target
differs. Keep the preview archive immutable. Copy the new bytes to the
documentation repository, update its version and digest checks and remove
the pending-tag notice before publication. Run `npm run build` and
`npm run check:quality` there.

Each receipt is SHA-256 over its section without `receipt`, serialized as
compact UTF-8 JSON in insertion order. The download includes hashes of
the source files. The receipt binds the titles, notes, metrics and source
digests. It changes when wording changes. Fixture equality is a separate
requirement for comparing like populations. Do not combine cohort sizes.
