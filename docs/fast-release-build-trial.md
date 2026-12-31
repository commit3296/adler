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
platform. Intel macOS adds the two workspace variants described below.
The checkout is the PR head. Superseded runs can be cancelled.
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

## Intel macOS code generation

In the [previous remote trial](https://github.com/commit3296/adler/actions/runs/52977600510)
all 402 Intel dependency artifacts were fresh, yet Cargo took 344.4 seconds
after restore. Even eliminating all transfer time would miss five minutes.
The PR job now runs a local comparison with `--intel thin` on that host.
Manual dispatch retains the original transfer experiment.

The control uses the locked release profile with one codegen unit. After
checking cold and restored binary equality, the job restores the same
verified dependency snapshot separately for eight and sixteen units.
Only the four workspace packages receive per-package Cargo overrides.
Each variant must rebuild them, reproduce the Web inputs, retain the
control hit count with zero third-party misses and pass the original
archive, smoke, rollback and receipt checks. Compiler settings can change
binary bytes. Compare size and hash and require separate runtime evidence
before considering any actual profile change.

The receipt keeps the control pair under `builds`. Compare
`builds[1].cargo_ns` with each `variants[].cargo_ns`, adding the respective
top-level or per-variant `restore_ns` when reporting readiness. Record the
SDK, compiler and CPU count. All arms use the same workspace rustc timer.
It checks the observed codegen flags and CLI LTO setting and forwards the
final link to `/usr/bin/cc`. Under `timings_ns`, `link` is nested in
`adler`, which includes ThinLTO in the thin profile. Subtracting link time
does not isolate LLVM alone. Crate invocations may overlap. Never sum those
fields to get wall time. Fixed order and instrumentation limit comparisons
to a first screening on this runner.

To investigate LTO separately on a native Intel Mac with the Web bundle
already built, use a new output directory for each invocation. Each profile
needs its own cold build and snapshot. The PR does not run the off variant.

```sh
trial_dir="$(mktemp -d)"
for lto in thin off; do
  python3 -B scripts/fast_release_build.py x86_64-apple-darwin \
    --commit "$(git rev-parse HEAD)" --output "$trial_dir/$lto" --intel "$lto"
done
```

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
