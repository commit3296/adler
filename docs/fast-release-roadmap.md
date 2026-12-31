# Adler Fast Release · Five minutes from main to verified release

[Implementation and trial commands for stages 1–5](fast-release-trials.md)

**Proposal · 2026-12-31 · base `c8f28080839d`.** Keep Rust, five native
targets, four crates and the existing quality requirements. A 300-second
full release is an engineering target. Current evidence rules it out
with the existing pipeline. This plan authorizes no publication, waiver,
infrastructure spend or change to branch protection.

[Timeline](evidence/fast-release/timeline.md) · [CI and CodeQL](fast-release-ci-audit.md) · [Native builds](fast-release-build-audit.md) · [Publication and rollback](fast-release-publish-audit.md)

## 1. Decide what counts

Start the release clock at the merge of the final stable revision into
main. If an input specific to that release was prepared earlier and reused,
also report elapsed time from the first such operation, including delays.
Ordinary development and PR review have a separate clock from the first
release PR push. Record both. No RC binary can stand in for a stable
version. If a defect requires a new SHA, retain the failed attempt and
report time to recovery across revisions.

Stop at the last successful external check. Require the peeled tag, four
available crate versions with verified contents, five downloadable signed
archives with matching bytes, a clean install and smoke test, and the
public guide, quality data and fallback from the approved docs commit.
Record the install method. Keep a source install and a prebuilt install
distinct. A deployment check alone does not prove public visibility.

Record queue time, manual approval, retries, uploads, registry propagation
and verification inside the clock. Separately report time from the
authorized publish dispatch, CI latency, machine time and approval wait.
Only an explicitly approved stable SHA can proceed to irreversible work.

### What we observed

| Measurement | Observed | Implication |
|---|---:|---|
| Main CI start to latest recorded workflow or Pages completion, v0.19–v0.23 | Median 62:48, range 40:46–227:53 | Historical proxy across different policies. Merge and last external check times are incomplete |
| v0.23 main CI start to publication dispatch | 72:38 | Includes the 30:01 [native rehearsal](https://github.com/commit3296/adler/actions/runs/52607577830) and later checks and decisions. The remaining time cannot all be assigned to approval |
| v0.23 dispatch to signed archive workflow completion | 26:05 | Published crates trigger another five builds |
| v0.23 dispatch through Pages success | 28:11 | Last recorded endpoint. Public smoke completion is unknown |
| Latest RC required checks | CodeQL 9:03, CI 8:15 | Both currently exceed the entire budget |
| Latest RC artifact workflow | 29:27 including retry | Intel Cargo alone took 18:48. Apple Silicon lost its first runner request |
| v0.23 release-plz step plus signing job | 276 + 36 = 312 s | Even perfect reuse of binaries leaves a separate serial blocker |
| Latest RC timed campaigns | Local 151.253 s, Actions 154.640 s | Running both sequentially consumes 305.893 s before setup or publishing |

In [v0.21](https://github.com/commit3296/adler/actions/runs/52381508927)
13 arm64 and two Intel Mac jobs were cancelled with no runner or steps.
In the latest RC the [arm64 cancellation](https://github.com/commit3296/adler/actions/runs/52965838034/job/163989587204)
explicitly reported capacity constraints. Track unassigned jobs separately
from compiler failures. The cancellations overlapped other work.

The latest RC passed 56/60 and 50/60 performance comparisons. Both runs
remain failures under [Q12](v0.24.0-quality-checklist.md#q12--p0--rehearse-release-and-rollback--release-owner).
Resolve the history regression independently. A faster workflow cannot
clear it. Freeze required campaigns before sampling. Keep the powered
host isolated, three rounds, 3 warmups, 41 samples, 35-second pauses,
zero timeouts, parity and the +10% limit per median and p95. No selective
reuse of successful samples. Keep all diagnostic and failed runs.

## 2. Test the critical path before committing to a date

The present path starts publication after final checks and approval,
then the release event rebuilds every archive. Proposed dependencies follow.
Arrows represent required inputs. Parallel work uses separate machines.

```text
Stable main SHA
  ├─ CI branches ──────────────── required aggregate ─┐
  ├─ CodeQL and applicable security checks ───────────┤
  ├─ five trusted builders ────── reconcile receipts ┤
  │    └─ verified arm64 archive + server pair → Q12 ┤
  └─ package and docs preview verification ──────────┘
               ↓ all required evidence + owner approval + SHA recheck
       core → server → MCP → CLI → tag and release
               ↓ verify tag and trusted artifact identities
       sign → upload → read back → clean install and smoke
               ↓ registry checks and all stable checks passed
       promote docs → verify public guide, data and fallback
```

The Q12 branch can start early only with its own inputs verified and the
host idle. Final acceptance still depends on all five receipts. If policy
requires full reconciliation first, include that dependency in its start.
The server test pair must be built from the pinned revisions with matching
compiler, features, fixtures and harness. Measure transfer to the Mac.
No overlapping load on the benchmark host.

**One possible allocation for testing feasibility**, in seconds since merge.
These are ceilings to try to falsify. No measured run supports them yet.

| Deadline | Work that must already be done | Budget |
|---:|---|---:|
| 55 | Verified arm64 CLI and both server executables ready on the Mac | 55 s |
| 210 | Q12 completed, all native receipts reconciled, CI, security, packages and docs preview green | 155 s for Q12 in parallel with up to 210 s elsewhere |
| 215 | Owner decision recorded, final revision and evidence rechecked | 5 s |
| 260 | Four ordered publications available and tag event delivered | 45 s |
| 285 | Signing, public byte checks, clean install, registry readbacks and smoke complete | 25 s |
| 300 | Docs promoted and externally verified | 15 s |

There is no slack. An owner delay counts in full. Without an available
reviewer the five-second slot is unrealistic. A 55-second input deadline
is already below the observed Apple Silicon **job** by 489 seconds. If
both campaigns remain mandatory serially, the 300-second target fails
before considering other work. Keep both in the model until the release
owner records the applicable requirement. Never remove coverage to meet
the target.

For each measured attempt calculate the earliest finish from the dependency
graph. At a join take the latest required completion. Add only subsequent
serial intervals. Compare with actual wall time and explain gaps. Never
sum parallel job durations or add stage percentiles to predict a cycle p95.

## 3. Implementation sequence

Run stages 1–3 first. Stages 4–7 can proceed independently once telemetry
and the trust model exist. Stages 8–10 depend on their outputs. Owners are
roles, not assignments to named maintainers.

| Stage | Owner and scope | Deliverable and acceptance test |
|---|---|---|
| 1. Baseline | Release engineering, both repos | Emit one versioned timeline per SHA from read-only job and deployment data. Reproduce the five historical intervals. Reject missing end markers, mixed SHAs, reversed clocks and silent loss of attempts |
| 2. Proof of feasibility | Build, security and runtime owners | Measure the warm Intel and arm64 build floor, CodeQL extraction, package verification and isolated Q12 input latency independently. Compute the actual longest path. Identify any non-overlapping chain over 300 s before funding runners |
| 3. Evidence gate | Release owner, [gate](../scripts/release_gate.py) and both release workflows | Shadow-check trusted workflow, SHA, version, per-target attempt IDs, digests, CI, Q12 and docs pins. Inject stale main, wrong feature, failed Q12, missing receipt and replayed approval. Block every invalid case before enabling enforcement |
| 4. PR and main checks | CI and security | Trial the [CI split](fast-release-ci-audit.md) and a separate CodeQL runner experiment. Preserve the two protected contexts and security query set. Compare commands, output digests and injected failures. First milestone is both checks within 300 s, then 210 s including queues |
| 5. Native compilation | Build engineering | Follow the [build matrix](fast-release-build-audit.md). Compare clean, dependency-only warm and remote restore on each platform. Keep source and embedded UI fresh. Reject stale bytes. Start with Intel and Apple Silicon. Only vary compiler settings after measuring the warm ceiling |
| 6. Runner availability | Infrastructure | Record request, assignment, completion and cancellation per attempt. Simulate a lost Mac job. Retry only confirmed infrastructure failures of non-publishing tasks, at most once automatically. Retain prior verified targets and reconcile all five. Compare hosted with approved isolated capacity before committing cost |
| 7. Registry and docs | Package and docs maintainers | Split the 276 s step into crate verification, upload and visibility. Rehearse with an isolated registry. Overlap independent readbacks, preserve dependency order. Prepare a pinned preview in parallel. Measure external Pages visibility on the next authorized releases |
| 8. Build once on trusted main | Release engineering | Hand verified stable archives to the tag workflow via authenticated run and artifact IDs. Revalidate producer, attempt, tag, feature map and bytes. Exercise a single-target retry and tampered or expired inputs. No RC or PR artifact is eligible. Retain the existing rebuild path for recovery |
| 9. Publish and recover | Release owner | Rehearse the [publication drills](fast-release-publish-audit.md) without public writes. Verify concurrent dispatch, partial crates, existing tag, changed asset, signature failure and stale Pages. Stop conflicting writes and restore the last good docs pointer. Prove an exact-SHA retry is safe |
| 10. Qualify the target | Release and QA | Compare full timelines against the baseline. Require verified public outcomes and operator review. Keep the five-minute claim open until the sample rule below passes. Publish measured misses, runner cost and remaining blockers |

### First three changes to review

1. **Read-only telemetry PR.** Capture repository, version, full SHA, docs
   SHA, workflow revision, event, run, attempt, job and artifact IDs,
   requested/started/completed timestamps, conclusion, cache class,
   toolchain, runner image and transfer bytes. Record authorization time
   without secrets. Use UTC across systems and monotonic durations within
   a single host. Preserve raw failures and explicitly flag clock skew.
2. **Diagnostic PR without write credentials.** On the same source and
   locked inputs compare no cache, downloaded sources and compiled
   dependencies. Measure native build, verification and cache save separately.
   Use at least three paired trials per variant as screening. Include one
   code-only change, one lockfile change and a forced miss. On a separate
   runner measure CodeQL extraction and queries with unchanged coverage.
3. **Shadow gate PR.** Validate the evidence against the existing decision
   without changing publication. Run negative tests for every input and
   compare results on an eligible fixture and both failed RC campaigns.
   Switch to enforcement only after independent review. Prototype promotion
   against private fixtures before connecting it to the signing job.

### Decision rules and fallback

- First eliminate the second stable build. Track whether the **dispatch**
  interval falls below ten minutes, then five. Keep reporting the full
  interval even when a dispatch meets those milestones.
- For the **full cycle**, test 30, 15, 10 and finally 5 minutes. These are
  decision points, with no delivery-date promise. If the fastest verified
  critical path exceeds a target, record the gap and the limiting dependency.
  Do not split the release clock or drop a check to qualify.
- Compare at least 20 consecutive full rehearsals for engineering feedback.
  Use an isolated registry and staging site. Mark simulated external waits
  explicitly. A rehearsal cannot qualify public delivery.
- Proposed service objective for the last 40 consecutive eligible stable
  release starts is at least 38 complete and verified within 300 seconds.
  Calculate nearest-rank p95 at position 38 with failed, abandoned or
  incomplete starts sorted as infinite. Retries retain the first timestamp.
  Start counting before outcomes are known. Report all starts, cold and
  warm subsets, failure rate, median, p95, maximum and runner minutes by OS.
  Treat a smaller sample as preliminary. The five historical proxies alone
  cannot establish a service objective.
- Stop a rollout on weaker validation, cache contamination, lost isolation,
  provenance mismatch or a failed recovery drill. Fall back to clean builds
  and the reviewed serial workflow. Revalidate changed artifacts. Immutable
  registry versions require a forward fix. Never move an existing tag.

## 4. Reproduce the audit

[Input snapshot](evidence/fast-release/timeline.json) and
[offline renderer](evidence/fast-release/replay.py) retain public timing
fields and aggregate local telemetry. From the repository root run

```sh
python3 -B docs/evidence/fast-release/replay.py | diff -u docs/evidence/fast-release/timeline.md -
```

For each tag from v0.19.0 through v0.23.0 match the peeled commit to
GitHub Actions runs by head SHA. Use push CI, the release-plz publication
(push through v0.21, manual thereafter), and release.yml triggered by the
release event. Use workflow creation and update timestamps, preserving
reruns. Match the stable docs commits from adler-docs PRs 10, 11, 12, 14
and 16 to their Cloudflare Pages checks. The observed endpoint is the
latest of those four finishes. Historical proxies omit unobserved time.
The manual archive cohort includes every dispatch since 2026-12-27 UTC
in the 60 most recent release.yml runs captured through run 52965838034.
For v0.21 inspect attempts 1–14 individually for unassigned jobs.

```sh
sha=$(git rev-parse 'v0.23.0^{}')
gh api "repos/commit3296/adler/actions/runs?head_sha=$sha&per_page=100"
gh api repos/commit3296/adler/actions/runs/52381508927/attempts/1/jobs
gh api repos/commit3296/adler-docs/commits/6a6cc97784493449b88691ebd1eabc7c5d46b756/check-runs
```

For each RC use the first and last monotonic boundaries of the archived
host telemetry and the manifest digest from its saved budget. The
[publication audit](fast-release-publish-audit.md) identifies the workspace
paths. The snapshot can reproduce durations, not revalidate raw performance
samples. Use [paired replay](../bench/runtime/paired24.md) for that task.
