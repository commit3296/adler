# Registry quality checks

These checks measure two things independently. The metadata audit counts fields in
both input files before merging. The synthetic test checks how the Rust vote
aggregator handles artificial inputs, including conflicting and missing votes.
Neither check contacts sites or estimates accuracy on public profiles.

The [v0.19.0 registry audit](../../docs/v0.19.0-registry.md) adds a
separate check for merge precedence and default visibility. Run
`python3 bench/registry-quality/merge_audit.py` for aggregate counts.
Pass `--listing PATH` to compare the computed names with a captured
v0.18.0 listing. The report describes conflicts without changing the
catalog. It does not gate releases yet.

## Check the current tree

Use Python 3.11 or later and the repository Rust toolchain. Run these commands
from the repository root after fetching the locked Cargo dependencies.

```sh
python3 -m unittest discover -s bench/registry-quality
python3 bench/registry-quality/metadata.py
cargo test --locked --offline -p adler-core --lib synthetic_quality
python3 bench/registry-quality/snapshot.py > current.json
python3 bench/registry-quality/compare.py bench/registry-quality/history/v0.17.0.json current.json
```

CI runs the comparison after the workspace tests. An increase in false positives,
false negatives or either class's uncertain count fails the comparison. A decrease
in one cannot compensate for an increase in another. Numeric metadata changes are
reported separately. Review these changes even when the synthetic comparison passes.

| Exit | Meaning |
| --- | --- |
| 0 | Comparable, with no increase in a guarded count |
| 1 | At least one guarded count increased |
| 2 | Invalid arguments, missing counts, inconsistent totals or another invalid report |
| 3 | Different audit or synthetic suite digest, or different class sizes |

## Reproduce the release history

The [v0.16.0](history/v0.16.0.json) and [v0.17.0](history/v0.17.0.json)
reports use the same test module and metadata audit. Each records the release
commit, input file hashes and the hashes of both measurement scripts.
Use trusted local tags and Git, tar and Cargo. To prime the Cargo cache for
an older release, run `cargo fetch --locked` in a checkout of that release.

```sh
python3 bench/registry-quality/snapshot.py --tag v0.16.0 > before.json
python3 bench/registry-quality/snapshot.py --tag v0.17.0 > after.json
python3 bench/registry-quality/compare.py before.json after.json
```

The command extracts the tag into a temporary directory, installs the current
test module and compiles that release with its own lockfile and isolated build
directory. The original working tree stays in place. Recreating an older
snapshot therefore requires the older dependencies in the local cache.

The suite digest covers the entire [Rust test module](../../adler-core/src/synthetic_quality.rs).
If it changes, rerun both releases with the same new suite before comparing.
When advancing the baseline, review the results first, keep previous releases
in history and update the CI reference. If the metadata script changes, rebuild
both reports. The comparison suppresses metadata differences until the audit
digests match. It checks the v1 schema and reconciles totals with both files.

## Read the counts

- The metadata denominator includes disabled and overlapping entries. A source
  tag describes attribution. A missing tag leaves attribution unresolved at the
  entry level. The schema has no per-entry verification date. File timestamps
  and example values cannot establish freshness.
- The example value `blue` is tracked because it can be a placeholder. Its
  presence alone gives no evidence that an example is valid or invalid.
- The synthetic inputs are votes with manually assigned truth labels. The
  test skips networking, response parsing and site-specific rules. Six cases
  assume presence and six assume absence. Some deliberately contain errors.
- Decided cases equal TP + TN + FP + FN. Coverage divides decided cases by all
  cases. Accuracy among decisions divides TP + TN by decided cases. The
  false-positive and false-negative rates among decisions use FP + TN and
  FN + TP respectively. Undefined ratios are null. Each class has a separate
  uncertain count. Run the Rust test with `-- --nocapture` to see the ratios.
