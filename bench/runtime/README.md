# Local Web runtime comparison

This check measures startup, a single saved-history read and graceful
process exit. It uses only loopback health and history requests. The
client never starts a scan or reads existing history.

## Builds and sampling

- **Baseline** is [v0.18.0](https://github.com/commit3296/adler/tree/95a9f36226d178a789945de83e3fb409fdb38b29)
  from a clean Git archive. The archive omits `.git`, so the embedded
  commit string is unknown. The tag resolved to
  `95a9f36226d178a789945de83e3fb409fdb38b29` before extraction.
- **Candidate** is the development build at
  `31337c55fdd0b883a3ba9ad6acbbdfadf495cac4`, after stage 7. The
  manifest still says 0.18.0. Use the revisions and binary hashes to
  distinguish the builds.
- Both builds use the locked dependencies for their own revision, the
  default features and the workspace release profile on
  `aarch64-apple-darwin`. Each includes the Web UI built from that revision.
  The published macOS binary has a different feature set and was excluded.
- The machine was an Apple M5 with 10 logical CPUs and 32 GiB of RAM,
  running macOS 27.0.1. The compiler was rustc 1.98.1. The host was
  shared and the OS file cache was left warm.
- For each workload and build, three warmups precede 41 measured
  processes. The order within each pair alternates. Every process uses
  a temporary home and cache. The runner checks both binary hashes
  before and after the run and verifies the fixture after each process.

The idle workload starts with an empty directory. The history workload
uses 200 schema 5 files containing 32 synthetic results each. The runner
checks the count, order, IDs and totals for all 200 rows in the
returned list. Identical fixture digests are required for comparisons.

Ready time starts before process creation and ends after the first
successful health check. The client retries connections at 1 ms intervals.
History time includes the loopback connection and response transfer.
Exit time starts with SIGTERM after the last response has been validated
and ends when `wait4` returns. This measures graceful shutdown with no
request in flight. It does not measure cancellation of active tasks.

CPU is user plus system CPU time for the entire child lifetime. It
excludes the Python client and is expressed in milliseconds. Peak RSS
is the high-water mark of each child, converted to MiB for display.
The p95 is the 39th ordered value of 41. Median changes use unrounded
values. The [raw samples](v0.19.0-macos-arm64.json) also include maxima.

## Results

| Workload | Metric | Baseline median | Candidate median | Median change | Baseline p95 | Candidate p95 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| idle | Ready (ms) | 89.24 | 52.42 | -41.3% | 1011.00 | 985.23 |
| idle | Exit (ms) | 1.84 | 1.82 | -1.1% | 4.44 | 3.38 |
| idle | Process CPU (ms) | 85.97 | 51.01 | -40.7% | 95.64 | 58.36 |
| idle | Peak RSS (MiB) | 29.50 | 28.44 | -3.6% | 30.72 | 29.78 |
| history | Ready (ms) | 100.68 | 64.12 | -36.3% | 983.06 | 985.58 |
| history | Read history (ms) | 13.32 | 9.96 | -25.2% | 18.53 | 61.86 |
| history | Exit (ms) | 2.58 | 2.25 | -12.7% | 4.05 | 4.31 |
| history | Process CPU (ms) | 104.53 | 66.60 | -36.3% | 138.28 | 82.33 |
| history | Peak RSS (MiB) | 33.42 | 31.97 | -4.3% | 35.42 | 33.94 |

Median CPU time fell by 40.7% for idle processes and 36.3% with history.
The largest observed RSS went from 32.00 to 32.41 MiB for idle processes
and from 36.33 to 35.31 MiB with history.

The median history read fell from 13.32 to 9.96 ms, but p95 increased
from 18.53 to 61.86 ms. Readiness p95 was close to one second on both
builds. Two earlier attempts stopped on timeouts before a complete
comparison was available. The second timed out during a baseline health
check. The final run used a 100 ms timeout per health probe within the
15 second readiness window for both builds. All retries count toward
startup time. Repeat on an isolated host and investigate slow history
reads before setting a budget or claiming a general speedup.

See the [follow-up dependency comparison](../../docs/v0.19.0-dependencies.md#runtime-comparison) for a second baseline and updated builds.

## Reproduce

Use Python 3.11 or later on macOS or Linux. Prepare two clean source
directories at the revisions above, with the correct release dependencies
cached locally. In each directory build the matching UI, then the CLI.

```sh
(cd adler-server/web && npm ci --offline && npm run build)
cargo build --offline --locked --release -p adler-cli
```

Set `BASELINE` and `CANDIDATE` to the respective absolute paths to
`target/release/adler`. From the current repository root run the following
with other build and test jobs stopped.

```sh
set -e
python3 bench/runtime/measure.py --baseline "$BASELINE" --candidate "$CANDIDATE" \
  --profile release --samples 41 --warmup 3 > runtime-local.json
python3 bench/runtime/report.py runtime-local.json
python3 -m unittest discover -s bench/runtime
```

The runner rejects mismatched targets or features. The build profile
is supplied by the operator. Verify build flags separately. The report
reader rejects incomplete samples, altered summaries and incompatible
fixtures or methods. CI checks the archived measurements and the table
without timing a shared runner.

## Stage 08 history cost

See the [stage 08 decision](../../docs/v0.21.0-stage08.md). The paired
lab uses Python 3.11+ and a macOS or Linux host. Set `ADLER_019` and
`ADLER_020` to the corresponding release executables for the same target.
Use the same features throughout. Run commands from the repository root.

```sh
cargo build --release --locked -p adler-cli --features impersonate
python3 bench/runtime/history08.py --v19 "$ADLER_019" --v20 "$ADLER_020" \
  --candidate target/release/adler --checkpoint reads.partial > reads.json
```

Run the [save and retention comparison](save08.md) separately to produce
`saves.json`. Pass `--isolated` to both runners only on a dedicated host.
The default comparison uses three rounds. Keep partial results if a runner
exits with status 1. Each failed read records the operation, phase, binary,
run, warmup flag and timeout status. The checkpoint is replaced after each
set of paired trials. For a quick smoke test use
`--rounds 1 --warmup 0 --samples 1`. A smoke test cannot satisfy the budget.

```sh
python3 bench/runtime/budget08.py reads.json saves.json > budget.json
cargo test --release --locked -p adler-server --features adler-core/impersonate \
  --lib api::history_profile::history_phases -- --ignored --exact --nocapture
python3 scripts/audit_history_views.py target/release/adler
```

Profile the server separately from timing requests. The ignored test emits
a JSON object with in-process timings in nanoseconds. The HTTP runner
measures milliseconds through the last byte. The split at response headers
includes buffering effects. Do not subtract independent percentiles.
CI validates recorded samples and synthetic projections only. It does not
run the performance comparison or enforce a wall-clock threshold.

If a read round fails, preserve the complete failed campaign. A separate
diagnostic round can use the same command with `--rounds 1`, a different
checkpoint path and output `retry.json`. Add `--retry retry.json` to the
budget command to include that round. It must match the original build
hashes, machine, fixtures, isolation and sampling plan. The original error
remains a blocker. No partial samples enter the paired comparisons.

### Comparing the optimized reader with stage 08

Build the pre-optimization executable from `bc2b7a5` with the same
release profile, target and feature set. Add `--before "$ADLER_STAGE08"`
to the read command above. This rotates four builds and checks SHA-256
of the complete response bytes for each route across the two candidate
builds, including warmups and repeated requests. A mismatch fails the
round. The earlier releases have different JSON contracts and are checked
on shared fields only.

The new runner splits connection setup, request send and response headers
in failure records. Successful samples report connection setup within
`headers_ms`. The serial phase profiler disables helper threads so that
all clocks run on the profiling thread. Use HTTP measurements for the
end-to-end effect of concurrency. See the
[follow-up measurements](../../docs/v0.21.0-history-optimization.md).

For a separate view of repeated reads over established connections, run

```sh
python3 bench/runtime/steady08.py --before "$ADLER_STAGE08" \
  --candidate target/release/adler > steady.json
```

Each round starts one server per build and opens one HTTP connection
per server. Automatic reconnects are disabled. The client alternates
the leading build and measures each request through receipt of the last
byte before validating responses. Keep this diagnostic separate from
the fresh-connection budget. The `before_diagnostics` field of the main
budget compares only rounds where both candidate builds completed every
trial. An older release failure still disqualifies the full round.
