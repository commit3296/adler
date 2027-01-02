# Repeated warm history reads at 200 files

In four [Q12](paired24.md) campaigns on 11df501, every one of the 48 warm
processes at 200 files had a higher median direct-read time in its last
ten observations than in its first ten. Medians of those window medians
went from 54 to 90 µs for v0.23.0 and 55 to 94 µs for the candidate.
At 201 files they went from 48 to 57 µs and 47 to 56 µs. These observations
alone do not establish the cause. Use the process as the unit of
replication. The 41 timings in a single process need not be independent.

## Record

Use a fresh Q12 manifest, optimized servers with their adjacent Cargo
logs and the [same host controls](balance24.md). Record AC power and
isolation separately. Run this trial alone on the dedicated Mac. Avoid
overlap with Q12, compilation and the order experiment. Retain every
attempt in its own directory, including failures.

```sh
p=bench/runtime/warm24.py
pmset -g batt
python3 -B "$p" record "$MANIFEST" "$OUT" "$OLD_SERVER" "$NEW_SERVER"
pmset -g batt
python3 -B "$p" replay "$MANIFEST" "$OUT"
tail -1 "$OUT/host.jsonl"
```

Choose a nonexistent output path. Require both commands to succeed
and the final host row to show exit code zero. Retain the original
manifest digest, replay digest, raw files and telemetry. Replay verifies
96 raw pairs, the before and after bindings and the reconstructed report.
It cannot prove isolation or authenticate the host counters.

## Read diagnostic.json

Three rounds cover overwrite and production creation, each with both
a two-build comparison and a control using the candidate for both
slots. Each of these 12 groups runs eight consecutive process pairs.
Each process performs three warmups and 41 timed observations under
the original 15-second child deadline. All observations remain in the
raw files. Each pair reports the direct-read median, p95 and
[window drift](paired24.md#explain-one-completed-campaign) per process.

The first four pairs launch in AB, BA, BA, AB order, then the second
four repeat the pattern. A is the baseline in odd rounds and the
candidate in even rounds. Each half gives each arm two launches in
each position and the same average launch index. This balances a linear
trend in launch order. It cannot remove nonlinear drift or CPU migration.

For each metric, `single_percent` lists all eight changes relative to
the baseline slot. Each half compares the median of four candidate
process statistics to the median of four baseline process statistics.
For p95 this uses four separate 39th observations after sorting each
process by duration. There is no pooled percentile.

Compare `single_gap_pp` (absolute differences in percentage points
between pairs 1 and 5, 2 and 6, 3 and 7, 4 and 8) to `half_gap_pp`
(the absolute difference between the two four-pair estimates). Inspect
each group separately, especially the identical-build controls. Smaller
gaps indicate better repeatability in that trial. A small gap does not
exclude a systematic bias. Keep both estimates and the individual
changes visible. This diagnostic never changes the Q12 verdict.

```sh
python3 - "$OUT/diagnostic.json" <<'PY'
import json, statistics, sys
with open(sys.argv[1]) as source:
    for group in json.load(source)["groups"]:
        for metric in ("median", "p95"):
            item = group[metric]
            print(group["round"], group["production"], group["same_build"], metric,
                  statistics.median(item["single_gap_pp"]), item["half_gap_pp"],
                  item["first_four_percent"], item["last_four_percent"])
PY
```
