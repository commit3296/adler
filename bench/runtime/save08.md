# Reproducing stage 08 saves and retention

Use a dedicated macOS or Linux machine with Python 3.11+, Rust, CMake,
the locked dependencies and built Web assets. The comparison uses an
optimized server test executable to time the persistence functions
directly. Web assets are build inputs only. No server or scanner is
started. Run from the repository root.

```sh
set -eu
lab=$(mktemp -d)
mkdir "$lab/v20"
git archive v0.20.0 | tar -x -C "$lab/v20"
cp -R adler-server/web/dist "$lab/v20/adler-server/web/"
cp -R adler-server/src/history_bench "$lab/v20/adler-server/src/"
printf '\nmod stage08;\n' >> "$lab/v20/adler-server/src/history_bench.rs"

build_harness() (
  cd "$1"
  cargo test --offline --locked --release -p adler-server \
    --features adler-core/impersonate --lib --no-run --message-format=json > "$2.log"
  python3 - "$2" <<'PY'
import json, shutil, sys
with open(sys.argv[1] + ".log") as log:
    [executable] = [event["executable"] for event in map(json.loads, log)
                    if event.get("executable") and event["target"]["name"] == "adler_server"]
shutil.copy2(executable, sys.argv[1])
PY
)
build_harness "$lab/v20" "$lab/baseline"
build_harness "$PWD" "$lab/candidate"
python3 bench/runtime/save08.py --baseline "$lab/baseline" \
  --candidate "$lab/candidate" > saves.json
```

Add `--isolated` only if the host was dedicated to the benchmark. Keep the
Cargo logs beside the binaries. The supervisor checks the core features
and test profiles in those logs. The harness checks model 2 on v0.20.0
and model 3 on the candidate after each direct read. Test executable hashes
differ from those of CLI release builds. The candidate test binary
includes test-only phase hooks. Their thread-local clock stays inactive
during the save workload.

## Measurement contract

- Each child starts with a private copy of the same 200 schema 5 files used
  for the read benchmark. At 200 it overwrites item 199. At 201 it adds
  item 200, then checks that item 0 alone was evicted. Each record contains
  32 synthetic outcomes. Restoration and result checks are outside timing.
  This repeats a fixed input to exercise the warm validation cache. Workloads
  with continuously changing source files can have different cache hit rates.
- `save_prune_ms` adds the intervals spent in save and prune, excluding
  progress markers. `direct_ms` times immediate readback through
  `try_load`. This read follows a write even in a fresh process.
- Each round has three warmups and 41 measured iterations per arm. Cold
  uses one process per iteration and alternates the leading build. Warm
  reuses one process per arm, alternating the leading build by round.
  The filesystem cache remains uncontrolled. Peak RSS is the largest
  child high-water mark for that arm, including setup and warmup.
- A 15-second deadline covers each child by default. A failed trial emits
  the operation, 1-based iteration including warmups, completed measured
  samples, exit status and timeout indicator. The command then exits
  nonzero. Never combine partial samples with a rerun.
- Medians use the middle value. p95 uses nearest rank. Timing thresholds
  do not gate CI.
