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
platform. Intel macOS adds repeated workspace rebuilds and a runtime trial.
Windows adds an independent pair to check linker reproducibility.
The checkout is the PR head. Superseded runs can be cancelled.
Record those cancellations. Each target transfers a timing receipt.
For PR 240 alone the arm64 Mac also retains the verified cold archive
and its check file for one day in `diagnostic-arm-<run>-<attempt>`.
The two binary hashes must match before staging. Verify the run, head,
target, timing hashes and archive receipt independently before using it
for the history comparison. This trial creates no shared Cargo or npm cache.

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

## Windows linker reproducibility

In [two](https://github.com/commit3296/adler/actions/runs/53000078686)
[runs](https://github.com/commit3296/adler/actions/runs/53280359488)
the Windows rebuild reused all 413 dependency artifacts. Its executable
had the same size and identical `.text` bytes as the cold build. Both
the COFF timestamp and `.rdata` changed. Section hashes alone do not
identify the cause of the latter difference.

For PRs, `--windows-repro` runs a second cold and restored pair after
the normal pair. It empties the Cargo home, target and output directories
and removes the snapshot before starting over at the same absolute paths.
Both candidate builds use [cargo rustc](https://doc.rust-lang.org/cargo/commands/cargo-rustc.html)
with `-- -C link-arg=/Brepro` for the final `adler` executable only.
This tests the installed linker's response to an experimental switch.
No release configuration, dependency flags or PE bytes are edited.
Manual dispatch retains its original settings.

Compare `builds` and `windows_repro.builds` in the same receipt. Each
pair records its own `restore_ns`, snapshot digest and `binary_identical`.
Require the same Web inputs, full dependency reuse and matching hit counts.
The control retains its measured result even when the binaries differ.
The candidate requires identical full executable SHA-256 digests or the
job fails with an incomplete receipt. Never substitute archive, section
or timestamp-excluded hashes. A matching pair tests same-host rebuilding
only. It cannot establish reproducibility across machines or checkouts.

## Intel macOS code generation

In the [previous remote trial](https://github.com/commit3296/adler/actions/runs/52977600510)
all 402 Intel dependency artifacts were fresh, yet Cargo took 344.4 seconds
after restore. Even eliminating all transfer time would miss five minutes.
The PR job now runs a local comparison with `--intel thin` on that host.
Manual dispatch retains the original transfer experiment.

The [first Intel screen](https://github.com/commit3296/adler/actions/runs/52988260731/job/164064074909)
measured 384.0, 278.8 and 466.3 seconds including restore for one, eight
and sixteen codegen units. The eight-unit executable grew from 25.87
to 27.11 MiB. One observation cannot establish either repeatability or
the effect on runtime.

In [three follow-up pairs](https://github.com/commit3296/adler/actions/runs/53000078686)
eight units reduced median build and restore time from 314.72 to 233.82 s.
Four of twelve runtime p95 comparisons exceeded +10%. The next screen
tests four units on the same workload and measures same-binary variation.

The control uses the locked release profile with one codegen unit. After
one cold build, restore the same verified snapshot before every warm
build. Pair order is 1 → 4, 4 → 1 and 1 → 4. Include all three pairs.
Only the four workspace packages receive per-package Cargo overrides.
Each variant must rebuild them, reproduce the Web inputs, retain the
control hit count with zero third-party misses and pass the original
archive, smoke, rollback and receipt checks. All executables with the
same settings must be byte-identical, including cold and warm controls.

The receipt keeps the cold and first warm controls under `builds`.
Concatenate `[builds[1]]` and `variants` for all six warm rows. Group by
`pair` and compare `cargo_ns + restore_ns` by `codegen_units`. Record the
SDK, compiler and CPU count. All arms use the same workspace rustc timer.
It checks the observed codegen flags and CLI LTO setting and forwards the
final link to `/usr/bin/cc`. Under `timings_ns`, `link` is nested in
`adler`, which includes ThinLTO in the thin profile. Subtracting link time
does not isolate LLVM alone. Crate invocations may overlap. Never sum those
fields to get wall time. A hosted machine may drift during these trials.

The same job keeps a verified executable per setting until the runtime
comparison finishes. The [history reader](../bench/runtime/history08.py)
uses numeric loopback only and 200 synthetic records with 32 outcomes
each. Three rounds alternate the two executables, with three warmups
and 41 timed observations per arm and route. Each process serves a
first and a repeated GET after readiness. The collector checks the
fixture, responses and binary identities. Failures or incomplete data
invalidate the job. `runtime.comparisons` reports per-round median and
p95 changes from one to four units. Positive changes indicate slower
reads. A change above 10% is flagged for review. Raw observations and
startup and memory summaries are under `runtime.rounds`. This is a
shared-host read screen. It does not exercise saves or grant Q12 approval.

After 35 seconds the job repeats the same three rounds on the same
one-unit executable in both roles. Inspect `runtime_control.comparisons`
separately. Timeouts and invalid responses also fail this control. The
control runs later on the same runner and can reveal instability, but
its deltas must never be subtracted from the measured changes.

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
