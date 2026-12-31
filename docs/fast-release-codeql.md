# Rust CodeQL timing experiment

The [previous trial](https://github.com/commit3296/adler/actions/runs/52977281326/job/164027561780)
spent 333 s extracting Rust, 48 s finalizing and about 233 s on queries
and interpretation. Manifest loading took 125 s within extraction.
Autobuild took 3 s. Even removing the entire manifest cost would leave
the 651 s job over budget. The measured improvement must include cache
transfer, setup and post-job time.

The [first warm comparison](https://github.com/commit3296/adler/actions/runs/52988260612/attempts/3)
used two x64 machines on Ubuntu 26.04. The uncached job took 558 s and
the warm job 478 s. The earlier uncached job took only 410 s. Hardware
and setup variation make comparisons across attempts unreliable.

## Compare standard hosted runners

[The workflow](../.github/workflows/fast-release-analysis.yml) compares
three fresh Linux machines on one PR head. The two
[standard Ubuntu 24.04 runner labels](https://docs.github.com/en/actions/reference/runners/github-hosted-runners#standard-github-hosted-runners-for-public-repositories)
provide four CPUs and 16 GB of memory for public repositories. Both are
free on this public repository. No self-hosted or larger runner is selected.

| Job | Runner | Cargo |
|---|---|---|
| timing | ubuntu-24.04 | Control without restore |
| cached | ubuntu-24.04 | Isolated x64 cache |
| arm | ubuntu-24.04-arm | Isolated ARM64 cache |

Use the x64 pair to measure dependency reuse. Compare cached x64 with
cached ARM64 to screen for a faster machine. The two comparisons run
independently so an unavailable ARM runner cannot suppress the x64 check.
All jobs verify their native architecture and record CPU model where
available, CPU count, memory, cgroup limits, runner image and Rust version.
Compare the image versions and compiler revisions before interpreting results.
Include setup and any CLI download in job time. Keep queue time separate.

All three use the same analysis steps and a fresh CodeQL database with
Rust security-extended. The pinned action's [linked version](https://github.com/github/codeql-action/blob/536ab0cf61cdc964bbc218ac93b5274e7c297b2c/src/defaults.json)
is 2.27.7. Its [platform selection](https://github.com/github/codeql-action/blob/536ab0cf61cdc964bbc218ac93b5274e7c297b2c/src/platform.ts#L18-L33)
uses the [native Linux ARM64 bundle](https://github.com/github/codeql-action/releases/tag/codeql-bundle-v2.27.7)
on the ARM machine. Both cache jobs disable incremental compilation
and route the [extractor's Cargo output](https://github.com/github/codeql/blob/main/rust/extractor/src/config.rs)
outside the checkout to a separate directory. The pinned Rust cache
action targets dependencies and registry data. It runs only on the
same-repository trial PR branch. Its key includes the runner architecture
and workflow run ID, which stay the same for a retry on that runner label.
There is no reuse between workflow
runs, production, or release jobs. The manual trigger keeps its original
uncached analysis. No SARIF or database is uploaded.

All three fingerprint the checked-out revision, tracked Rust files
in the CodeQL source archive, query output paths, tool and pack
versions where available, rule IDs and complete SARIF result objects.
Missing tracked Rust files fail the receipt even when all three runs
omit the same file. The comparisons reject missing or mismatched digests. Only counts and
digests leave the jobs. The pinned [analysis action](https://github.com/github/codeql-action/blob/536ab0cf61cdc964bbc218ac93b5274e7c297b2c/src/analyze-action.ts#L343-L347)
exposes the database path. [Database upload cleanup](https://github.com/github/codeql-action/blob/536ab0cf61cdc964bbc218ac93b5274e7c297b2c/src/database-upload.ts#L59-L62)
is disabled here. Inspect the logs for extraction warnings, coverage,
query pack and toolchain versions. A matching digest alone cannot prove
identical semantic coverage or qualify a release.

## Repeat on the same run

Wait for the three jobs and both comparisons to succeed. Confirm each
candidate saved its own cache in the post-job log. Set RUN to the numeric
analysis workflow run ID. Repeat the entire workflow to obtain concurrent
controls and both warm samples. Keep every attempt in the report.

```sh
gh run rerun "$RUN"
gh run watch "$RUN" --exit-status
gh run view "$RUN" --json jobs --jq '.jobs[] | [.name, .databaseId, .startedAt, .completedAt, .conclusion]'
```

Use each new job ID for the retry. Verify the restore hit, the extractor
target directory and the total durations for each group. Distinguish a
cache miss from a measured warm sample. Separate job and queue time.
If only one job was retried, flag the retained control. This experiment
cannot establish a cross-run hit rate or a p95.

```sh
gh api "repos/{owner}/{repo}/actions/jobs/$JOB/logs" |
  grep -E 'Runner: |Model name:|cpu.max:|memory.max:|Cargo cache hit|cargo_target_dir:|LoadManifest|CodeQL trial:|##\[group\](Extracting rust|Finalizing rust|Running queries for rust)'
python3 -B -m unittest discover -s scripts -p 'test_fast_release_codeql.py'
actionlint .github/workflows/fast-release-analysis.yml
```
