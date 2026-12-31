# Fast Release · publication and verification audit

Reviewed Adler `c8f28080839ddbcb3982a59ceb73204a32acf3cb` and
[adler-docs at 7ad6de7](https://github.com/commit3296/adler-docs/tree/7ad6de76025400f82a73ba815acbac6921fab9bc).
The current RC remains on hold. This audit changes no publication rights.

## What the five-minute clock must cover

Start at the final stable commit on main. Count queueing, all required
checks on that SHA, performance, approval, retries, registry availability,
signed assets, a clean install and public documentation verification.
Record the shorter interval from authorized dispatch separately. Also
track human wait and infrastructure wait individually. A fast dispatch
can still follow a slow release.

The two most recent stable releases used manual dispatch. These durations
use each Actions run's UTC creation and update timestamps. The last
column spans the first dispatch through successful signed asset upload
and readback. The workflows overlap by a few seconds. Neither series
includes preflight on main, independent installation or Pages deployment.

| Stable version | Dispatch to end of release-plz | Release event through signed assets | Elapsed |
| --- | ---: | ---: | ---: |
| v0.22.0 | [309 s](https://github.com/commit3296/adler/actions/runs/52535659546) | [1,062 s](https://github.com/commit3296/adler/actions/runs/52536569300) | 22 min 48 s |
| v0.23.0 | [324 s](https://github.com/commit3296/adler/actions/runs/52620089738) | [1,242 s](https://github.com/commit3296/adler/actions/runs/52620984265) | 26 min 05 s |

The [v0.23.0 publish job](https://github.com/commit3296/adler/actions/runs/52620089738/job/162832240191)
spent 3 seconds checking package contents and 276 seconds in release-plz.
Success appeared for core at 21:45:23 UTC on 2026-12-29, server at
21:46:17, MCP at 21:47:20 and CLI at 21:48:23. The log does not separate
compilation, upload and registry propagation within each interval. The
[signing job](https://github.com/commit3296/adler/actions/runs/52620984265/job/162846434621)
took 36 seconds. At those timings, release-plz and signing alone took
312 seconds even if the second build and all other stages cost zero.
Two releases are insufficient for a p95 estimate.

On the [c8f2808 rehearsal](https://github.com/commit3296/adler/actions/runs/52965838034),
the reserved Mac recorded 151.25 seconds locally and 154.64 seconds with
the Actions archive. These are elapsed telemetry windows, including
supervision. To reproduce, subtract the first `monotonic_start_ns` from
the last `monotonic_end_ns` in each archived
`artifacts/v0.24.0-c8f28080839d/rc1-{local,native}-c8f2808/host.jsonl`
relative to the workspace root. Running both sequentially took 305.89
seconds before any publication. [Q12](v0.24.0-quality-checklist.md#q12--p0--rehearse-release-and-rollback--release-owner)
requires a full campaign on the reviewed revision. Each campaign includes
36 historical and 24 production comparisons. The rehearsal used two CLI
builds. Clarify the required build provenance before scheduling the next
candidate. Preserve all attempts, including both failed campaigns, and
hold on any miss. The [measurement plan](v0.24.0-rc.1.md#measurement-plan)
includes two 35-second HTTP pauses on an isolated powered host. Do not
run builds or concurrent benchmarks there while sampling.

## Current publication path

1. A push to main can prepare a release PR. The
   [configuration](../release-plz.toml) filters commits, enables semver
   checks and assigns the workspace tag and GitHub Release to adler-cli.
   After merge, the [maintainer procedure](../CONTRIBUTING.md) requires
   rechecking the exact final SHA. A previous RC or PR build cannot stand
   in for the result of that merge.
2. A manual [release-plz dispatch](../.github/workflows/release-plz.yml)
   checks the stable workspace version, full SHA, clean tracked files,
   remote main and tag. The serialized job regenerates the embedded Web
   assets, packages all four crates and [checks packaged files](../scripts/verify_crate_archives.py).
   It repeats the [gate](../scripts/release_gate.py) before publication.
   This gate does not consume CI results, benchmark budgets or native
   receipts. Today the maintainer reconciles them.
3. The dependency chain is
   [core](../adler-core/Cargo.toml) → [server](../adler-server/Cargo.toml)
   → [MCP](../adler-mcp/Cargo.toml) → [CLI](../adler-cli/Cargo.toml).
   Publishing in parallel risks unresolved workspace versions. Keep
   dependency order and verify availability before continuing. The
   configured 20-minute publish timeout bounds the wait on failure. The GitHub App creates the tag and Release that trigger the
   downstream workflow.
4. [release.yml](../.github/workflows/release.yml) builds five native
   binaries again on the release event. A manual run only creates
   rehearsal artifacts. The [set verifier](../scripts/verify_release_set.py)
   binds five distinct unpacked executables, archive hashes, features,
   smoke checks and v0.24 upgrade evidence to a commit and version. The
   [rollback check](../scripts/audit_rollback24.py) uses pinned public
   v0.23.0 artifacts. The signer rechecks hashes, signs and verifies all
   five archives with the expected tag identity and issuer, uploads
   15 assets and compares downloaded bytes. Signing is restricted to the
   release event. A public release can exist before binaries are ready.
5. [Docs CI](https://github.com/commit3296/adler-docs/blob/7ad6de76025400f82a73ba815acbac6921fab9bc/.github/workflows/links.yml)
   runs build, quality, isolated previews and link checks. Per the
   [deployment instructions](https://github.com/commit3296/adler-docs/blob/7ad6de76025400f82a73ba815acbac6921fab9bc/README.md#deploy),
   Pages deploys production from docs main. The
   [preview sync](https://github.com/commit3296/adler-docs/blob/7ad6de76025400f82a73ba815acbac6921fab9bc/scripts/preview-024/sync.mjs)
   compares generated files with reviewed pins. The
   [quality checker](https://github.com/commit3296/adler-docs/blob/7ad6de76025400f82a73ba815acbac6921fab9bc/scripts/check-quality.mjs)
   still expects v0.23.0 as the stable download. A green preview cannot
   establish that the stable pointer changed or that the public site
   serves the intended revision.

## Proposed changes and decision tests

| Order | Experiment | Acceptance and failure behavior |
| --- | --- | --- |
| 1 | Record immutable release evidence keyed by repository, full stable SHA, version and attempt. Include CI, Q12, all native receipts, package manifest, docs SHA and approval. Time each package's verification, upload, availability and registry readback, the release event delay, signing, clean install and Pages visibility. | Shadow the existing gate first. Reject stale, missing, mismatched, partial and failed evidence before writes. Detect deadlines separately from release correctness. Retain unsuccessful attempts in the timing dataset. |
| 2 | Prepare trusted main builds, Web assets and docs preview alongside CI. Start Q12 when its required inputs are verified and the dedicated host is free. Evaluate a protected dependency cache for package verification using an isolated registry rehearsal. | Compare cold and warm timings for each package. Key by compiler, target, inputs, profile and features. Exclude untrusted writers. Preserve package verification, locks and embedded asset checks. Do not benchmark by publishing test versions to crates.io. |
| 3 | Promote the exact previously verified stable archives. Pin the protected source workflow, event, repository, reviewed main SHA, successful run, per-target attempt, artifact IDs and digests before dispatch. Authenticate the binding independently of files inside the archives. | Re-run the complete set verifier and bind the tag's peeled SHA before signing. Keep signing in release.yml at the tag with minimal permissions. Test an unauthorized producer, expired evidence, replaced bytes, mixed runs, a valid single-target retry, a different feature set, an RC and a moved main. On failure hold, rebuild under trusted provenance and revalidate changed inputs. |
| 4 | Overlap independent registry readbacks with subsequent publications. Test bounded parallel signing and verification only after reconciliation. Prebuild the matching docs preview and verify all generated pins. | Preserve serialized publication, GitHub App event delivery, all five successful signature checks before upload and byte-for-byte public readback. No publication credentials in preview jobs. Measure queue plus transfer costs and stop if the change saves no time. |
| 5 | Reconcile public outputs with the reviewed manifest. Verify all four registry versions, checksums and downloaded package contents, the tag, five archives and their signatures. Perform a clean version-pinned install in isolation and smoke-test it. Record the installation method. | Promote the reviewed docs revision only after stable verification. Check the public guide, quality link, downloaded JSON digest and prior fallback. Record the last successful external read as completion. Treat missing visibility or incomplete readback as incomplete release. |

The target requires measured improvements in both preflight and publication.
For example, a 155-second campaign and 36-second signing job leave only
109 seconds for all other serial work within 300 seconds. That includes
the wait for benchmark inputs, approvals, registry publication and public
verification. Treat this as a feasibility test. Do not report a dispatch-only
or prebuilt result as a complete five-minute release.

## Recovery drill

- Simulate a partial registry publish before tagging. Verify exact published
  contents before retrying the same approved SHA. A matching existing tag
  already makes the gate skip a duplicate. A conflicting tag or moved main
  must halt the operation.
- Simulate interruption after tagging. Reconcile public assets before any
  retry. The existing uploader uses `--clobber`. Require explicit handling
  of conflicting public bytes before automating retries. Recover via the
  original release event, preserving immutable versions and tag identity.
- On failed upgrade or docs checks, hold promotion, retain or restore the
  previous docs pointer and verify the prior download. Follow the
  [history recovery procedure](v0.24.0-rc.1.md#recovery) and plan a new
  version for an immutable package defect. Record the failure and time to
  recovery independently of the original release duration.
