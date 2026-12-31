# Rust CodeQL timing experiment

The [previous trial](https://github.com/commit3296/adler/actions/runs/52977281326/job/164027561780)
spent 333 s extracting Rust, 48 s finalizing and about 233 s on queries
and interpretation. Manifest loading took 125 s within extraction.
Autobuild took 3 s. Even removing the entire manifest cost would leave
the 651 s job over budget. The measured improvement must include cache
transfer, setup and post-job time.

## Experiment

[The workflow](../.github/workflows/fast-release-analysis.yml) compares
two fresh hosted Linux machines on the same PR head. Both use the same
steps, the same CodeQL action revision, Rust with security-extended,
and a new database. Only the candidate disables incremental compilation
and routes the [extractor's Cargo output](https://github.com/github/codeql/blob/main/rust/extractor/src/config.rs)
outside the checkout to a separate directory. The pinned Rust cache
action targets dependencies and registry data. It runs only on the
same-repository trial PR branch. Its key includes the workflow run ID,
which stays the same for a retry. There is no reuse between workflow
runs, production, or release jobs. The manual trigger keeps its original
uncached analysis. No SARIF or database is uploaded.

Both jobs fingerprint the checked-out revision, tracked Rust files
present in the CodeQL source archive, query output paths, tool and pack
versions where available, rule IDs and complete SARIF result objects.
The comparison rejects missing or mismatched digests. Only counts and
digests leave the jobs. The pinned [analysis action](https://github.com/github/codeql-action/blob/536ab0cf61cdc964bbc218ac93b5274e7c297b2c/src/analyze-action.ts#L343-L347)
exposes the database path. [Database upload cleanup](https://github.com/github/codeql-action/blob/536ab0cf61cdc964bbc218ac93b5274e7c297b2c/src/database-upload.ts#L59-L62)
is disabled here. Inspect the logs for extraction warnings, coverage,
query pack and toolchain versions. A matching digest alone cannot prove
identical semantic coverage or qualify a release.

## Repeat on the same run

Wait for the first pair and comparison to succeed. Confirm the initial
candidate saved its cache in the post-job log. Set RUN to the numeric
analysis workflow run ID. Repeat only the candidate and its downstream
comparison. Keep the first attempt in the report.

```sh
job=$(gh run view "$RUN" --json jobs --jq '.jobs[] | select(.name == "Measure Rust analysis with isolated Cargo cache") | .databaseId')
gh run rerun "$RUN" --job "$job"
gh run watch "$RUN" --exit-status
```

Use the new job ID for the retry. Verify the restore hit, the extractor
target directory and the total durations for each group. Distinguish a
cache miss from a measured warm sample. Separate job and queue time.
Repeated jobs share the same first-attempt control. This experiment
cannot establish a cross-run hit rate or a p95.

```sh
gh api "repos/{owner}/{repo}/actions/jobs/$JOB/logs" |
  grep -E 'Cargo cache hit|cargo_target_dir:|LoadManifest|CodeQL trial:|##\[group\](Extracting rust|Finalizing rust|Running queries for rust)'
python3 -B -m unittest discover -s scripts -p 'test_fast_release_codeql.py'
actionlint .github/workflows/fast-release-analysis.yml
```
