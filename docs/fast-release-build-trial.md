# Fast Release · native build trial

The [diagnostic workflow](../.github/workflows/fast-release-build.yml) addresses
the feasibility and dependency reuse questions from the
[native audit](fast-release-build-audit.md). It runs five parallel jobs on
GitHub-hosted runners. Each job compares builds of the same revision on one
machine. The normal release workflow, feature map, release profile, signing
and publication policy stay independent. Trial receipts cannot satisfy Q12
or authorize promotion.

## Trigger and scope

Opening, updating or reopening the same-repository PR from
`fast-release/stages-1-5` into `release/v0.24.0-rc.1` runs a pair for each
platform. The checkout is the PR head. Superseded runs can be cancelled.
Record those cancellations. The PR trial transfers only a small timing
receipt per target. It creates no shared Cargo or npm cache.

When manual dispatch is available, supply the full reviewed checkout SHA.
For a separate **optional**, large transfer experiment, use the following
command from a clean checkout of the intended remote branch. The five jobs
upload compiled third-party dependency snapshots for one day. Use this
option only for public source inputs with no private build configuration.

```sh
gh workflow run fast-release-build.yml --ref "$(git branch --show-current)" \
  -f expected_sha="$(git rev-parse HEAD)" -f remote=true -f downloads=true
```

Both inputs default to false. Each job uses read-only repository permissions
and no publication secrets. The remote experiment sends the tar through
Actions artifacts, downloads it by that job's artifact ID and compares its
SHA-256 to the original local receipt before extraction. A mismatch,
different producer or incomplete trial fails. There is no lookup by prefix,
no restore across jobs and no release cache writer. Queue, upload and
download durations come from the Actions timeline.

## What the driver measures

1. **Cold.** Start with empty Cargo home and target directories. Build the
   locked release CLI for the native host. Require all workspace packages
   and no third-party hits in Cargo's compiler-artifact messages.
2. **Dependencies.** Remove all workspace packages with a targeted Cargo
   clean. Require the executable to be gone. Pack the remaining target
   tree, delete it, verify the snapshot digest and restore. Rebuild offline
   against the same downloaded sources. Require all workspace packages
   rebuilt and at least one genuine third-party hit. Record partial misses.
3. **Downloads.** If selected, clear all compiled outputs again. Build
   offline with the downloaded sources and require zero compiler hits.
   This isolates compilation from package acquisition.

Each arm checks for the actual Web bundle bytes, archives the binary,
validates the unpacked banner against SHA, version, target and features,
and runs the [smoke tests](../scripts/release_archive.py). During the
v0.24 transition each arm also runs the [rollback test](../scripts/audit_rollback24.py)
against the pinned public v0.23.0 archive and rechecks the receipt and bytes.
Record the binary and archive digests separately. Packaging timestamps
can change archive hashes. Investigate differences in binary digests before
considering any form of reuse for promotion.

## Reading the results

Download `fast-release-timing-<target>-<attempt>/trial.json`. Check
`diagnostic`, `complete`, every build's `complete`, and the job conclusion.
A missing file, cancellation or incomplete run cannot demonstrate a gain.
Keep the original timestamps even on retry.

- Durations ending in `_ns` are monotonic nanoseconds. Compare cold
  `cargo_ns` against `restore_ns` plus warm `cargo_ns`. For a remote run
  include the download step. Report clean, save, upload and snapshot size
  separately and account for them wherever they remain on the critical path.
- Include archive smoke, rollback, verification, setup, Web and queue time
  in native readiness. Compare against 210 seconds for the full matrix.
  The 55-second arm64 input budget also needs both server test executables
  and delivery to the dedicated Mac. This trial measures only its CLI branch.
- The fixed order estimates a best case for local reuse. OS caches remain
  warm. The same-job artifact round trip cannot establish cross-run cache
  hit rates. Screen at least three pairs per variant on matching images.
  Compare source-only and lockfile changes, fresh Web assets and forced
  misses independently. Keep the no-cache fallback.
- Preserve the operator's original release gate and compiler flags. A hit
  alone provides no basis to modify production workflows.

Run the lightweight fixture checks from the repository root.

```sh
python3 -B scripts/test_fast_release_build.py
actionlint .github/workflows/fast-release-build.yml
```
