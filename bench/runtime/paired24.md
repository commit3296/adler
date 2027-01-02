# Paired history checks for v0.24.0

These are the fixed plans for the dedicated macOS arm64 host. Timing
thresholds do not run in ordinary CI. CI exercises deterministic controls
in [test_paired24.py](test_paired24.py). The [legacy reader](paired12.py)
remains separate. To check the three v0.23 campaigns against their saved
budgets when the external archive is available, run from the project root.

```sh
python3 -B bench/runtime/paired24.py legacy ../artifacts/v0.23.0-2bdbde996d29
```

The [replay record](../../docs/evidence/v0.24.0/stage08/legacy-budgets.json)
covers 108 historical comparisons. It does not grant a v0.24 exception.

## Freeze before looking at results

Use Python 3.11+ and a clean, reviewed checkout at the exact candidate
commit. Set `OLD_CLI` to the published v0.23.0 macOS arm64 executable.
Use an optimized `NEW_CLI` with impersonation support from the reviewed
commit. Use absolute paths. Keep the release archive, build provenance
and artifact checksums for a separate review. Both executables must
identify the expected target, features, version and short Git commit.
The collector records compiler revisions from embedded Rust source paths.
Compiler revisions of independently published CLIs can differ.

Prepare two clean source trees with the built Web assets. Copy the same
`adler-server/src/history_bench/stage08.rs` and
`adler-server/src/history_bench/stage08/stage24.rs` from the candidate
into both. Use the following environment when building each server test.
Set `REVISION` to the full Git commit used to export that tree. Build
separately in each tree. Keep the executable and Cargo JSON log together
as `$SERVER` and `$SERVER.log`.

```sh
export ADLER_BENCH_COMMIT="$REVISION"
export ADLER_BENCH_RUSTC=$(rustc -V | cut -d' ' -f2)
export ADLER_BENCH_TARGET=$(rustc -vV | sed -n 's/^host: //p')
cargo test --locked --offline --release -p adler-server --features adler-core/impersonate \
  --lib --no-run --message-format=json > "$SERVER.log"
python3 - "$SERVER" <<'PY'
import json, shutil, sys
with open(sys.argv[1] + ".log") as log:
    executable, = [e["executable"] for e in map(json.loads, log)
                   if e.get("executable") and e["target"]["name"] == "adler_server"]
shutil.copy2(executable, sys.argv[1])
PY
```

The ignored identity test reports the build-time revision, target,
compiler version and hashes of both embedded harness files. These
declarations assume the reviewed source export. The manifest also binds
the actual CLI and test bytes, compiler revisions, Cargo logs, features,
profile, supervisor sources, response digests, saved revisions, machine
and schedule. A clean rebuild is required if the test harness changes.

```sh
p=bench/runtime/paired24.py
set -- "$OLD_CLI" "$NEW_CLI" "$OLD_SERVER" "$NEW_SERVER" "$MANIFEST"
python3 -B "$p" freeze "$@" --candidate-commit "$(git rev-parse HEAD)" --run-id "$RUN_ID"
python3 -B "$p" run "$@" --output "$OUT" --isolated
python3 -B "$p" replay "$MANIFEST" "$OUT"
```

Use a new manifest path, run ID and output directory per attempt. Archive
the freeze digest independently before running. Restrict traffic to
loopback, supply AC power, retain telemetry and confirm host isolation
before passing `--isolated`. Both checks of the actual artifacts must
match. Preserve incomplete runs. Do not combine attempts. Each complete
budget binds all raw receipts. Replay takes the original manifest and
checks the stored receipts, including the final identity comparison.

## Independent limits for both workloads

Run three rounds of three warmups plus 41 timed observations per arm,
with a 15-second deadline per child in persistence trials and a 35-second
pause between HTTP rounds. List and direct GET use opposite leading arms
on successive iterations, rotating again by round. Cold saves alternate
the leading arm each iteration. Warm saves rotate the leading process by
round. The fixture has 200 files with 32 synthetic outcomes each.

- Historical budget · 36 comparisons. Four HTTP reads per round and
  eight save/prune or immediate readback cases using overwrite at 200
  and insertion plus eviction at 201.
- Production budget · 24 comparisons reported separately. Each round
  measures no-clobber create at 199→200 and 200→201, both cold and warm,
  with save plus prune and immediate readback as separate operations.

Use the middle and 39th ordered values for median and p95, computed on
raw integer nanoseconds. Sum save and prune per observation before ranking.
Every operation and round must satisfy `10 × candidate ≤ 11 × baseline`
on both statistics. Any miss returns status 1, including an excess hidden
by display rounding. No shared-host, timeout, parity or partial result can
pass. Inspect `budget.json` for the two verdicts and every absolute timing.

For diagnostics only, use separate empty output locations. The same-build
control uses the candidate for both arms. Neither command issues a release
verdict.

```sh
python3 -B "$p" diagnose "$OLD_SERVER" "$NEW_SERVER" "$REVERSE_OUT" --reverse
python3 -B "$p" diagnose "$OLD_SERVER" "$NEW_SERVER" "$CONTROL_OUT" --same-build
```

## Explain one completed campaign

Run `python3 -B bench/runtime/history_phases24.py "$CAMPAIGN"` where the
directory contains `manifest.json` and `series/`. The diagnostic replays
the original receipts before reporting raw nanoseconds per round,
workload and binary. For the median and p95 of combined save and prune,
it shows both components of the actual ranked observation. The two
separate phase percentiles generally come from different samples.

For immediate reads, compare the order groups as well as the paired
result. Position zero starts first. All warm measurements within one
arm and round share a position, so a position difference can also reflect
the round. Use reverse-order and same-build diagnostics to investigate.
These breakdowns cannot replace the original comparison or exclude
observations from it.

The `direct_drift` field shows direct-read medians in observation order.
The three consecutive windows use the first 10, middle 21 and final 10
timed observations. The percentage compares the final window to the
first. Warm windows describe one process. Cold windows span many
processes. The [warm replication trial](warm24.md) tests how well
results repeat across processes with balanced launch positions.
