# v0.24 history write and direct read controls

Use [paired24.py](paired24.py) for the release decision. Copy the same
[stage08 module](../../adler-server/src/history_bench/stage08.rs) and
[stage24 test](../../adler-server/src/history_bench/stage08/stage24.rs)
into both source trees before compiling optimized server tests. The
`identity` test emits the hashes of both source files alongside the
embedded build identity. Production storage code comes from each checkout.

## Plan fixed before sampling

Run three rounds per workload. Each arm has three warmups and 41 measured
samples per round. Each fresh child has a 15-second timeout. A cold pair
uses two child processes for one iteration. A warm pair uses one process
per arm for the entire block. Alternate leading arm by round and, for cold
pairs, by iteration. Preserve failures, partial runs and the original order.

| Series | Files after publication | Starting files | Publication | Retention |
| --- | ---: | ---: | --- | --- |
| Historical | 200 | 200 | Replace ID 199 | Keep all |
| Historical | 201 | 200 | Replacement-capable insertion of ID 200 | Remove ID 0 |
| Production | 200 | 199 | Create ID 199 with no clobber | Keep all |
| Production | 201 | 200 | Create ID 200 with no clobber | Remove ID 0 |

Both series use the same read-only source of 200 files with 32 fictional
outcomes each. The child works on a disposable copy. Production prepares
an owned record before timing, then uses `persist::create`. The historical
test includes the clone in `persist::save`. Time `try_prune` and the
immediate `try_load` separately. Verify the reloaded revision, eviction
and restored source. A final untimed create checks survivor bytes, the
exact file count, failed duplicate publication and collision preservation.

For each sample sum the integer save and prune nanoseconds. Compute
the median and nearest-rank p95 of these sums and of direct reads
separately. The comparison threshold for each is +10% inclusive before
rounding. Production has 24 comparisons across two modes, two file counts,
two operations and three rounds. Report these separately from the 36
historical comparisons including 12 HTTP reads. Any failed arm, timeout,
parity failure or missing sample prevents a pass. Neither clock diagnostics
nor a faster subset can clear another result.

## Inspect a tail

Save rows contain `pid`, `arm_order` (zero leads), UTC epoch boundaries
`started_ns` and `ended_ns`, and `monotonic_start_ns` and
`monotonic_end_ns`. The latter pair projects a wall-clock reading onto
the supervisor's monotonic axis at child startup and uses the child's
Rust Instant interval. It includes progress markers between phases.
Use the individual `save_ns`, `prune_ns` and `direct_ns` for comparisons.
Align timestamped host telemetry by interval overlap. A coincident spike
alone cannot establish causation.

Run the following independently on each server test executable to inspect
large records, profile evidence, native fingerprint eviction, edited files
and fresh-process reloads.

```sh
"$SERVER_TEST" history_bench::stage08::stage24::phases --ignored --exact --nocapture
```

`PHASE24` reports diagnostic reads, typed JSON deserialization, derived
field refresh, serialization with buffered write and file sync on a scratch
file. These microbenchmarks omit directory publication and locking. They
cannot be subtracted from an end-to-end interval. `RELOAD24` checks real
reader latency and revision equality after eviction, external edits and
restart. Diagnose order and host variation separately via
`paired24.py diagnose` with `--reverse` or `--same-build`. Only attribute
a phase when an independent repetition supports that interpretation.

## Capture macOS host counters

After manifest freeze, use a fresh sidecar path and an absent output
directory. The wrapper delegates directly to the paired runner, preserving
its exit status. Confirm the dedicated host and the physical disk used
for temporary files first. The example assumes `disk0`.

```sh
python3 -B bench/runtime/telemetry24.py "$lab/host.jsonl" run \
  "$OLD_CLI" "$NEW_CLI" "$OLD_TEST" "$NEW_TEST" "$lab/manifest.json" \
  --output "$lab/campaign" --isolated
```

Use `--disk disk1` before the destination to select another disk.
Only host-wide CPU percentages and the requested disk's aggregate MB/s
are retained. No process list, command arguments or paths enter the log.
The first iostat value averages activity since boot and is discarded.
Each subsequent row represents the interval between successive deliveries,
approximately one second. Both UTC and monotonic boundaries are nanoseconds.
Use UTC for the save series or monotonic time for HTTP reads. Check the
clock source before joining. A delayed sample can overlap several requests.
Use a new sidecar for each attempt. A broken telemetry stream interrupts
the run and leaves the available checkpoints for inspection.
