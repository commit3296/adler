# Adler Fast Release · Stages 1–5

Run from the repository root with Python 3.11+ and the GitHub CLI for
read-only collection. These experiments leave existing CI, release
permissions and Q12 unchanged. Do not promote trial artifacts.

## Observe and model

The [collector](../scripts/fast_release_timeline.py) reports intervals
by head SHA, keeping earlier attempts, unassigned cancellations, steps,
artifact IDs, byte counts and the optional pinned Pages check. A retained
job on a retry can have a new ID and an earlier execution interval. The
collector matches the original name, timestamps and result and marks it
as retained. Skips have no execution time. Job names and timestamps
cannot authenticate a producer. Check artifact provenance separately.

```sh
python3 -B scripts/fast_release_timeline.py historical
python3 -B scripts/fast_release_timeline.py collect \
  2bdbde996d2985d7cca644c2527fc4426c536b82 \
  52607557168 52607577830 52620089738 52620984265 \
  --docs-sha 6a6cc97784493449b88691ebd1eabc7c5d46b756 --pages-id 162848001843 > stable.json
python3 -B scripts/fast_release_timeline.py collect \
  c8f28080839ddbcb3982a59ceb73204a32acf3cb \
  52965838034 52965808084 52965808097 > rc.json
python3 -B scripts/fast_release_path.py rc.json --rc-observations
python3 -B scripts/fast_release_path.py docs/evidence/fast-release/scenario.json
```

The five historical intervals reproduce the [timeline](evidence/fast-release/timeline.md).
Their archived summaries contain attempt counts only. Live collection
requires every numbered attempt and a completed run. It reports observed
endpoints only. Missing public install or smoke timestamps leave the full
cycle unknown. The Pages check timestamp does not measure the deployment
duration. The API may remove logs or artifacts after retention.

The [model](../scripts/fast_release_path.py) takes the maximum at joins
and adds serial steps. The [scenario](evidence/fast-release/scenario.json)
uses the aspirational roadmap budgets except for two 155-second Q12
windows, retained sequentially. It assumes verified stable archive reuse
and is deliberately optimistic. Setup and transport belong in the input
durations. The model cannot qualify a release. Keep the elapsed time
from first request to completion when measuring retried jobs.

## Safety and experiments

- [Shadow decision](fast-release-gate.md) compares independently supplied
  evidence against the existing release decision and can replay archived
  performance failures offline.
- [Parallel CI](fast-release-parallel.md) keeps the serial job as a control.
  [Separate analysis](../.github/workflows/fast-release-analysis.yml)
  times CodeQL on a standard hosted Linux runner without a second SARIF
  upload. The packaging job times Web preparation, Cargo packaging and
  archive verification. It does not publish packages.
- [Native trial](fast-release-build-trial.md) measures the dependency reuse
  ceiling. Keep same-host and remote results separate. A large-runner
  comparison needs separately approved capacity.

```sh
python3 -B -m unittest discover -s scripts -p 'test_fast_release*.py'
python3 -B scripts/fast_release_ci.py
actionlint .github/workflows/fast-release-*.yml
```

## Record an actual stable cycle

For a future stable release add `--markers events.json` to `collect`
with the two pinned docs arguments and all runs, including push CI,
push CodeQL, the trusted native rehearsal, release-plz dispatch and
release event. Supply one completed success per role. Preserve every
retry inside the run. Keep earlier superseded runs separately. Use
the same revision throughout. Input keys are

- `schema` (1), `sha`, `docs_sha`, `install_method` (source or archive)
- `events`, a mapping of UTC timestamps ending in Z for `merged`,
  `approved`, `registry`, `signatures`, `clean_install`, `smoke`,
  `public_guide`, `quality_data` and `fallback`.

Record each final outside check when the operator actually completes it.
Keep the original timestamps and evidence with the release. Missing or
reversed milestones invalidate the timing. The result is operator-reported
latency and cannot establish release eligibility. For a partial observation
omit the marker file and report the incomplete interval separately.

## First hosted trial · 2026-12-31 UTC

[PR 240](https://github.com/commit3296/adler/pull/240) used head
`ee8df943a680ce238761d5234a885701492b1f9b` and CI merge commit
`630dadb8d1597fa055d8fbfd42fe52f4afe30b3a`. Both had tree
`80d25859e3e8eeb442e7b8c3813b45eeb7cde9fc`.

- [Parallel checks](https://github.com/commit3296/adler/actions/runs/52973482164)
  took 615 s, including 587 s in the Rust lane. [Serial CI](https://github.com/commit3296/adler/actions/runs/52973481981)
  took 1,523 s. The latter downloaded 47.3 MB of system packages in 674 s
  and 22.2 MB in 138 s. Cache availability also differed. This pair cannot
  isolate the effect of the split. Both exceeded five minutes.
- [Rust analysis and packaging](https://github.com/commit3296/adler/actions/runs/52973482199)
  used separate hosted machines. CodeQL took 550 s overall with four
  threads, including 278 s extracting Rust, 38 s finalizing and 197 s
  running queries. The independent packaging job took 21 s including
  setup and offline controls. Neither job exercises registry publication.
- On the powered local arm64 Mac, cached offline release builds of the
  baseline server harness, candidate harness and local CLI took 44.67,
  57.46 and 47.18 s sequentially. Verifying identities took 0.66 s.
  The sum of these timed operations was 149.97 s, excluding archive
  delivery, Web preparation and sampling. The measurement used Rust
  1.98.1 and the [paired build procedure](../bench/runtime/paired24.md).
  Manifest digest `4ff9d541163ba4b6c587dd5afddeb93b4b4110450097492d8640c153b515d166`.

[Native jobs](https://github.com/commit3296/adler/actions/runs/52973482143)
ran one local pair per platform. The [timing extract](evidence/fast-release/first-pairs.json)
retains runner, tool input, digest and build records. Times below are in
seconds. Compare cold Cargo with warm Cargo plus restore, calculated
before rounding. Save, setup, verification and transfer are separate.

| Target | Cold | Warm | Restore | Warm + restore | Saved | Hits | MiB | Same binary |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| aarch64-apple-darwin | 480.1 | 162.1 | 4.5 | 166.6 | 65.3% | 402 | 1101.5 | yes |
| aarch64-unknown-linux-gnu | 136.8 | 81.5 | 1.5 | 82.9 | 39.4% | 356 | 817.1 | yes |
| x86_64-apple-darwin | 877.9 | 361.1 | 14.9 | 376.1 | 57.2% | 402 | 1106.4 | yes |
| x86_64-pc-windows-msvc | 675.4 | 268.0 | 8.0 | 275.9 | 59.1% | 413 | 1196.6 | no |
| x86_64-unknown-linux-gnu | 366.0 | 142.7 | 2.8 | 145.5 | 60.3% | 401 | 1186.8 | yes |

The Intel rebuild alone still exceeds the entire budget. On Windows
both binaries had 27,132,928 bytes and passed smoke and rollback but
their hashes differed. The following trial records COFF timestamps,
a hash excluding only that field and hashes of all PE sections. These
are diagnostics only. Preserve the full byte digest for every decision.
No trial file is eligible for promotion.

Reproduce the read-only workflow report with

```sh
python3 -B scripts/fast_release_timeline.py collect \
  ee8df943a680ce238761d5234a885701492b1f9b \
  52973481981 52973482164 52973482199 52973482143
```

## Shorter Q12 preparation

Only the baseline test executable and its Cargo log can be staged again.
Use a trusted local archive and a manifest digest recorded independently
at freeze time. For example, the [archived timeline](evidence/fast-release/timeline.json)
pins the original local RC manifest. Use a new destination each time.

```sh
python3 -B bench/runtime/restore_baseline24.py \
  "$ARCHIVE/rc1-local-c8f2808/manifest.json" \
  5e51eab8eb50d14f5469b485bac1fad703a24c4c242e41e89878d9f1fc79c81c \
  "$ARCHIVE/baseline" "$NEW_DIR"
```

Use `$NEW_DIR/baseline` as OLD_SERVER in the [paired procedure](../bench/runtime/paired24.md).
On mismatch rebuild from the pinned source. Verify the new candidate,
freeze fresh identities and repeat every measurement. A staged input
says nothing about either campaign's performance verdict.

For a scheduling experiment, add two durations to a scenario JSON and
run `python3 -B scripts/fast_release_path.py scenario.json --early-local`.
Supply `local_cli` and `server_pair` as elapsed times from the common
start to local readiness. Include contention or sequential compilation
on the same Mac. Supply `q12_setup` for local verification and freeze,
and `native_setup` for transfer, verification and freeze after both
the remote arm64 build and local sampling finish. Count each cost once.
No remote transfer or build may load the benchmark Mac during sampling.
The default scenario still waits for the native archive before either
series. Both scenarios retain two series and require all five platforms
before approval. Neither changes the release procedure.
