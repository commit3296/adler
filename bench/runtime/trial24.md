# Fast Release Q12 checkpoint trial

The [paired protocol](paired24.md) writes an atomic JSON snapshot after each
HTTP pair and each cold persistence pair. Repeatedly encoding every prior
sample also rewrites completed rounds and file counts. The experiment
keeps the latest completed prefix in the ordinary file and writes the
active HTTP round or persistence pair to a sibling `*.pending.json`.
The prefix is refreshed at the start of each HTTP round and after each
persistence pair. Errors and final results use the full snapshot.

Each pending file includes the campaign binding, all current metadata
and a `prefix_count`. During collection the latest rows are the first
`prefix_count` entries from the main file followed by the pending rows
(`rounds` for reads, `runs` for saves). If interrupted while replacing
a completed pair, both files may contain it. Keep both for inspection.
Never splice together campaigns or resume an incomplete run.

This is an isolated, single-process experiment. The command temporarily
wraps the supervisor's checkpoint writer and extends its harness hashes
with the trial and telemetry sources. The ordinary release reader rejects
trial results. All original hashes, the two 35 s pauses, process order,
three warmups, 41 observations, fixture checks, deadlines, raw timing
values, 60 comparisons and +10% limits are preserved. No work runs in
parallel with the samples except the existing host telemetry.

## Compare on the same host

Follow the [preparation and isolation requirements](paired24.md). Use
the same approved binary and log paths in both arms of the experiment.
Run the unmodified supervisor first, then the trial using fresh directories,
pins and IDs for each attempt. Replace `trial24.py` with `paired24.py`
for the control and use `telemetry24.py HOST.jsonl run` in place of
`trial24.py record HOST.jsonl`. Record power and load for every attempt.

```sh
p=bench/runtime/trial24.py
set -- "$OLD_CLI" "$NEW_CLI" "$OLD_SERVER" "$NEW_SERVER" "$DIR/manifest.json"
python3 -B "$p" freeze "$@" --candidate-commit "$REVISION" --run-id "$RUN_ID" > "$DIR/digest"
python3 -B "$p" record "$DIR/host.jsonl" "$@" --output "$DIR/series" --isolated
python3 -B "$p" replay "$DIR/manifest.json" "$DIR/series"
```

Replay even if the command reports a budget miss. Both commands return
1 for a miss. A missing budget, exception or incomplete telemetry requires
investigation. Compare wall time separately from the latency verdicts.

## Estimate serialization volume

On a complete original campaign, the following checks the original
receipts and counts the repeated JSON encodings of individual observation
objects under each checkpoint schedule.

```sh
python3 -B bench/runtime/checkpoint_bytes24.py "$CONTROL/manifest.json" "$CONTROL/series"
```

For the archived c8f2808 local campaign the model gives 142,308,859
versus 29,769,826 bytes. For the native campaign the figures are
142,317,229 versus 29,773,345 bytes. Both represent about 79% fewer
serialized sample bytes. They exclude metadata, JSON separators between
rows, physical disk effects and computation outside checkpointing. Only
a timed rerun can establish elapsed savings.
