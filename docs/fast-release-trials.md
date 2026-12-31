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
