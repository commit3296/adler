# Adler Fast Release · PR and main CI audit

The first experiment should target **CodeQL extraction and query time**.
Even instantaneous completion of the entire Rust, Web and registry test job
would have left the reviewed PR waiting over nine minutes for a required
check. Run the CI split as a separate experiment and retain both checks.

## Evidence and scope

The sample is [PR #238](https://github.com/commit3296/adler/pull/238),
head `c8f28080839ddbcb3982a59ceb73204a32acf3cb`, 2026-12-31 UTC.
All four workflows were created at 12:36:34. Elapsed time uses the API's
workflow creation and last update timestamps for these completed attempts.
Job time starts at the job's reported start. The workflows overlap.

| Workflow | Elapsed | Job time | Trigger and role |
| --- | ---: | ---: | --- |
| [CodeQL](https://github.com/commit3296/adler/actions/runs/52965808097) | 543 s | 536 s | PRs to main and pushes to main, required |
| [CI](https://github.com/commit3296/adler/actions/runs/52965808084/job/163989479907) | 495 s | 489 s | PRs and pushes to main, required |
| [Fuzz](https://github.com/commit3296/adler/actions/runs/52965808241) | 265 s | — | Selected PR paths including core and Cargo files |
| [Audit](https://github.com/commit3296/adler/actions/runs/52965808087) | 172 s | — | Selected manifest, lockfile and policy paths |

The main branch protection API at the time of review
reported strict required checks `fmt + clippy + test` and `Analyze (rust)`,
both bound to app 15368, with administrator enforcement disabled. Recheck
before changing job names. Use the same criteria for every release actor.
[Registry validation](../.github/workflows/validate-sites.yml) has its own
PR path filter and did not run in this sample. Preserve its deterministic
gate and the distinction between required checks and advisory observations.
Keep scheduled and manual workloads out of the PR duration unless they
actually delay the PR through resource contention.

The [stable timeline](evidence/fast-release/timeline.json) records main
push CI durations of 292, 398, 346, 365 and 473 seconds for v0.19.0
through v0.23.0 respectively. Only one of those five CI runs finished
inside 300 seconds. These are distinct revisions with changing test suites.
The PR sample cannot establish p95, cache effectiveness or release latency.
Record both event head and checked-out SHA, as the PR test tree can differ
from the final merged revision. Never use a green PR alone as proof for a
different release commit.

### Reproduce the timing breakdown

From a checkout with GitHub CLI read access, inspect the job timestamps and
the group boundaries in the CodeQL log while the logs are retained.

```sh
for run in 52965808084 52965808097 52965808241 52965808087; do
  gh api "repos/commit3296/adler/actions/runs/$run" \
    --jq '[.head_sha,.run_attempt,.event,.created_at,.updated_at,.conclusion]'
  gh api "repos/commit3296/adler/actions/runs/$run/attempts/1/jobs" --paginate \
    --jq '.jobs[] | [.id,.name,.started_at,.completed_at,.conclusion,
           (.steps | map([.number,.name,.started_at,.completed_at]))]'
done
gh run view 52965808097 -R commit3296/adler --log |
  grep -E 'CODEQL_THREADS|##\[group\](Extracting rust|Finalizing rust|Running queries for rust|Uploading code scanning results)'
gh api repos/commit3296/adler/branches/main/protection --jq .required_status_checks
```

## Independent bottleneck in CodeQL

The [workflow](../.github/workflows/codeql.yml) runs Rust with
`security-extended`. The build step took 2 s. The Analyze step took 514 s.
The log reported four threads. Approximate intervals between group markers
are 272 s for extraction (12:37:01 to 12:41:33), 40 s for database
finalization, 194 s for queries and result interpretation, then about 6 s
for upload and processing. Faster release linking alone cannot remove this
delay.

Compare the current runner with an isolated higher-capacity Linux runner
on the same PR input and separately on main. Record effective CPU count,
RAM, extraction diagnostics, query pack versions, query count, findings,
upload completion and queue time. Retain identical scope, failure policy,
SARIF category and permissions. Avoid duplicate competing uploads for one
revision in shadow runs. Never expose a privileged release host or shared
writable release caches to untrusted PR code. If extraction remains slow,
inspect its own dependency resolution and CPU utilization before choosing
a cache. Keep full analysis on the critical path. With 29 s of other
observed elapsed time, Analyze would need to finish in at most **271 s**
just to meet 300 s for PR checks alone. Any dependent release work requires
additional headroom.

## Split the serial CI job by its actual dependencies

[CI](../.github/workflows/ci.yml) ran a single Ubuntu job. Selected costs
from its step timestamps follow. Combined steps include all commands
within that step. Time them individually before attributing a delay.

| Steps | Observed work | Seconds |
| --- | --- | ---: |
| 1–4 | Setup, checkout, Rust toolchain and cache action | 43 |
| 5 | Clean source-only server and MCP documentation | 48 |
| 6–11 | Node setup, root schema validation, UI tests and build | 14 |
| 12–14 | Packaging, minimum Rust version, TLS check | 16 |
| 16–17 | Chromium installation and smoke tests | 23 |
| 19–20 | Clippy and workspace tests | 46 |
| 23 | Offline CLI build, listings, provenance and reviews | 37 |
| 24 | v0.24 contracts, external Rust consumer and HTTP | 59 |
| 25 | Historical snapshots, comparisons and Python tests | 18 |
| 27 | Repeated invariants and client parity | 19 |
| 28 | v0.23 populations, metadata and pilot | 80 |
| 31 | Three loopback integrity checks | 26 |
| 41–43 | BoringSSL toolchain, feature lint and tests | 23 |

The first split should keep the Rust workspace on a single machine and
move independent tests away from that workspace. Expand the split only
when measured transfer, queue and cache costs justify it.

```text
Same tested revision
  ├─ CodeQL Analyze (rust)                         → separate required check
  ├─ clean source docs                            ┐
  ├─ Web checks, npm audit and Chromium           │
  ├─ UI build → default Rust workspace            │
  │              ├─ package → external consumer   │
  │              ├─ CLI → populations and reviews │
  │              ├─ CLI → parity → quality preview│
  │              ├─ CLI + examples → guide, MCP   │
  │              └─ embedded UI → feature checks  │
  └─ schema and independent Python checks         ┘→ fmt + clippy + test
```

The diagram shows data dependencies. Start independent work as soon as its
inputs are available. A dependent Actions job waits for the whole producer
job, so split out a short producer only when transfer pays off.

1. **Clean docs.** Keep the source-only checkout free of `web/dist` and its
   target directory distinct from all embedded builds. Compare a separate
   job against overlapping this step with tests on another runner. The
   30 s Rust cache step alone is material relative to 48 s of work.
2. **Web.** The root schema check and the UI have separate package locks.
   Keep both installations. The [Web scripts](../adler-server/web/package.json)
   run type checking again in the build, and [Playwright](../adler-server/web/playwright.config.ts)
   builds again before preview. Test using the verified UI once in CI while
   retaining a self-contained local smoke command. Compare with rebuilding
   the UI locally in the Rust job. A 1 s build on this runner leaves little
   room for a slower upload, download and extra job queue.
3. **Rust workspace.** Run formatting early. Preserve stable lint, all
   targets, doctests, the 1.88.0 check with UI, TLS assertions, package
   verification and the optional feature tests. Build the default CLI and
   examples before feature-specific work. Avoid concurrent Cargo commands
   contending for one target directory. Keep
   [snapshot](../bench/registry-quality/snapshot.py),
   [lab06](../bench/registry-quality/lab06.py) and
   [lab08](../bench/registry-quality/lab08.py) on a provisioned Rust runner.
   They invoke offline Cargo internally. Fetch locked inputs before offline
   checks and test an empty cache explicitly.
4. **Runtime consumers.** Split step 23 into CLI production and review
   phases. Fan out step 28, parity and loopback checks after CLI creation.
   Keep full history and tags for lineage, frozen blobs and worktrees.
   Keep the invariants file from step 27 with step 36. The guide also needs
   the compiled examples and MCP needs its schema tools. Retain isolated
   homes, network namespaces, loopback and privilege drop. Preserve both
   clean preview generations and byte comparisons.
5. **Packaged consumer.** Step 24 needs a verified core crate plus the CLI.
   [The external consumer](../scripts/audit_rust24.py) builds offline in a
   fresh target to avoid reusing a stale path dependency. Separate this
   command from the CLI tests and preserve that clean target.
6. **Handoffs.** Prefer a single workspace when a large debug binary costs
   more to transfer than the overlap saves. For cross-job transfers, measure
   bytes and time, bind the producer and manifest to the checkout, attempt,
   platform, toolchain, features and content digests, restore executable
   permissions and verify before execution. Keep PR artifacts confined to
   unprivileged jobs in the same workflow. Keep publication credentials out
   of CI.

For sizing only, the path through setup, Web, package verification,
CLI/reviews and frozen metadata totals **178 s** (43 + 14 + 4 + 37 + 80).
This is arithmetic on selected steps in the original job. Earlier Cargo
work warmed later steps. The estimate excludes new queues and transfers
and cannot predict the duration of a rearranged workflow.

## Cancellation, migration and acceptance

- CI, [fuzz](../.github/workflows/fuzz.yml) and registry validation already
  cancel older runs by workflow and ref. CI also cancels superseded main
  runs. Require fresh successful checks on the exact publication SHA and
  abort promotion if main advances. Keep publishing and signing outside
  supersession groups.
- Evaluate PR-only cancellation for [Audit](../.github/workflows/audit.yml)
  and CodeQL. Use workflow plus PR number, with distinct run identities for
  other events. Preserve scheduled, manual and main analysis. This saves
  work on obsolete commits, with no guaranteed speedup on a single commit.
- Shadow the split on an isolated test branch under different job names.
  Map every existing command to one owner. Compare old and new outcomes,
  check counts and output digests on clean and warm runs. Include Cargo
  changes, UI-only changes, metadata changes, docs, forks and two rapid pushes.
- When switching, keep exactly one required `fmt + clippy + test` check.
  Give it direct dependencies on all mandatory jobs and unconditional
  result inspection. Fail on failure, cancellation, unexpected skip,
  missing output or mixed revision. Exercise each failure in rehearsal.
  Keep `Analyze (rust)` separate with the same app identity. Verify protection
  and merge eligibility on the next PR before retiring the old path.
- Compare per-workflow creation-to-completion p50 and p95, combined
  time to the last required success, total runner minutes and failure
  counts. Track warm, cold, retried and superseded runs separately. Retain
  failed attempts in the release timeline. Roll back to the serial job if
  coverage diverges, a missing check passes, or added queues and transfers
  erase the benefit. A faster PR still requires a separately timed main,
  release and post-publication path.
