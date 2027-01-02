# Order sensitivity of history reads at 200 files

The same-build control on d01f8ab showed candidate-slot changes of
+22.7%, −7.6% and +9.2% across three rounds for the median warm read
after production creation. The leading arm switched only between rounds.
The [phase report](paired24.md#explain-one-completed-campaign) cannot
separate a change of position from a change of round in that schedule.

This supplementary crossover holds the round fixed and changes which
process launches first. It covers the two 200-file cases in which
retention does not evict a scan. Leave the [Q12 campaign](paired24.md)
unchanged, including its HTTP comparisons, eviction cases, original order,
limits and all failed attempts. This tool never issues a release verdict.

## Run on the same Mac

Use the normal frozen Q12 manifest and the two server executables with
their Cargo logs. Keep the Mac on AC power and otherwise idle. Do not
sample at the same time as Q12. Choose a fresh, nonexistent output path.
Keep the initial manifest digest, power observations and replay digest
separately with this attempt.

```sh
p=bench/runtime/balance24.py
pmset -g batt
python3 -B "$p" record "$MANIFEST" "$OUT" "$OLD_SERVER" "$NEW_SERVER"
pmset -g batt
python3 -B "$p" replay "$MANIFEST" "$OUT"
```

The record command uses macOS iostat to write `host.jsonl`. The worker
checks the host, fixture and server identities before and after sampling.
It does not start either CLI. Keep failed or interrupted runs separately.
Require both commands to finish successfully and check that the final
telemetry row has exit code zero. Replay checks the 48 raw pair files and
their diagnostic summary against the manifest. It does not authenticate
the telemetry or establish host isolation.

## Interpret diagnostic.json

Each of three rounds measures overwrite and no-clobber creation, each
with fresh processes and with a process reused across observations.
Every combination runs two adjacent pairs, one with the normal Q12
sequence and one with the opposite sequence. Repeat this with the candidate
in both slots. The two-build experiment and this identical-build control
alternate which goes first by round and workload. Each block retains the
three warmups, 41 observations per slot, 15-second child timeout and
saved revision check. Every timed observation is retained.

Each entry in `pairs` identifies the round, production flag, mode and
same-build flag. For `direct` and `save_prune`, inspect the following
comparisons separately. Times are nanoseconds. Each comparison uses the
21st and 39th ordered values for median and p95. The original strict
+10% comparison is applied before rounding. A positive change means
the candidate is slower, or that starting second is slower for the
within-slot contrasts.

| Key | Compared quantities |
|---|---|
| forward, reverse | Candidate against baseline in that block's launch schedule |
| first, second | Candidate against baseline with both in the named launch position |
| baseline_second_vs_first, candidate_second_vs_first | Second against first for the same slot across complementary schedules |

For a position comparison, each sample index contributes once per arm.
Select the observation in that position from the two complementary
blocks. With cold processes, positions alternate within each block.
With warm processes, a slot occupies one position throughout a block.
The two slots in `*_second_vs_first.times_ns` refer to first and second
position, respectively. Compare each result with the matching
`same_build: true` entry, where both slots execute the same candidate.
Block drift, thermal state and other host effects can still influence
these estimates. Never subtract control percentages, omit outliers or
substitute these comparisons for the original Q12 results.
