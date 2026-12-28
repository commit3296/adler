# bench/ — Adler measured against the field

A reproducible benchmark of **Adler vs Sherlock, Maigret, Blackbird, and
Snoop** on the same fixed dataset of usernames and sites. The output is a
local `bench/RESULTS.md` — a markdown table with per-tool recall, precision,
and wall-clock numbers from your network.

`RESULTS.md` is **not** checked in: a single committed file gives a misleading
"official" verdict, and per-operator results vary too much (residential vs
datacenter IP, country, network conditions) for one number to mean much.

## What this measures

For each tool we run the same `(username, site-list)` job and compare the
tool's verdicts against a small **ground-truth** dataset of
`(username, site, expected)` triples. Positive labels come from registry
`known_present` examples and negative labels use generated usernames.
These are assumptions for this dataset. Neither source guarantees an
independent or current ground truth.

## Scoring saved results offline

Run `python3 bench/analyze.py` from the repository root to read existing
normalized results without invoking tools. Run the synthetic tests with
`python3 -m unittest discover -s bench -p 'test_analyze.py'`.

Every tool starts with the same labelled cohort. Each labelled case contributes once
to TP, FN, FP, TN, Uncertain or Missing. Uncertain means an explicit
abstention. Missing covers absent runs, omitted sites, null verdicts and
failed runs. The Errors column counts affected cases within Missing.
An unrecorded tool has every case missing.

| Metric | Calculation |
| --- | --- |
| Decision coverage | Binary decisions divided by all labelled cases, also shown within each class |
| Decided recall | TP / (TP + FN) |
| Precision | TP / (TP + FP) |
| Decided false positive rate (FPR) | FP / (TN + FP) |
| Mean wall time | One sample per successful timed run with a non-null verdict on at least one labelled pair |

A dash marks an undefined rate or unavailable timing. In particular, a
tool can have 100% precision and no decided negatives. Its decided FPR
is then undefined. Compare coverage alongside every rate.

Invalid labels, malformed normalized files, duplicate cases, duplicate
JSON keys and repeated results for one tool and user fail analysis with
exit code 2. Fix the reported input before relying on the report. An
input error leaves any previous report in place. If there are no matching
verdicts at all, analysis writes the missing counts and also exits 2.
Raw files ending in `.raw.json` are outside the normalized dataset.

## What this is NOT

- A raw-HTTP-throughput shootout. Tools differ in concurrency models and
  per-host throttling; wall-clock alone is only meaningful within the same
  network conditions.
- A replacement for the Criterion microbenchmarks under
  `adler-core/benches/`. Those measure CPU hot paths inside Adler itself;
  this harness measures live OSINT outcomes across tools and networks.
- A claim of "N× faster" or "X % more accurate" without measurement — both
  numbers come from running this harness on your network.
- A drop-in replacement for `--doctor`. This harness compares *tools*;
  `--doctor` validates *signatures*.

## How to run

```bash
cd bench/
./run.sh                  # install each tool in its own venv if missing,
                          # run over ground-truth.tsv, write RESULTS.md
./run.sh --tool adler     # one tool only
./run.sh --user torvalds  # one username only
./run.sh --clean          # wipe results/ and re-run
```

Re-running is idempotent: each `(tool, user)` pair is only re-run if its
`results/<tool>/<user>.json` is missing.

## Local runtime measurements

The [Web runtime comparison](runtime/README.md) uses two builds, isolated
temporary directories and synthetic history. It reports startup, history
read and shutdown times, process CPU time and peak memory. No external
sites or live scans are involved.

## Adler microbenchmarks

The Rust crate also carries Criterion benches for regressions that are too
small to show up in the field harness but run on every scan:

```bash
cargo bench -p adler-core --benches
cargo bench -p adler-core --bench registry
cargo bench -p adler-core --bench permute
cargo bench -p adler-core --bench correlate
```

Use them before and after a change to registry loading/filtering,
username permutation, correlation, or executor throughput. Criterion writes
HTML reports under `target/criterion/`; the manual GitHub Actions
`bench` workflow runs the same suite and uploads those reports as an
artifact. Treat hosted-runner numbers as advisory: compare runs from the
same runner class or, for serious tuning, from the same local machine.

Dependencies:

- **Python ≥ 3.11** plus `pip` and `venv`.
- **`adler`** on `PATH`. Build with the feature you want measured:
  `cargo install --path adler-cli --features impersonate` to include the
  TLS-fingerprint transport, or plain `--path adler-cli` to compare the
  baseline.
- **Network from a real residential IP** if you want representative numbers.
  Datacenter IPs see much higher Uncertain / NotFound rates across all
  tools — see Adler's *Detection rate* section in the root README.

## Files

```
bench/
├── README.md                  # this file
├── ground-truth.tsv           # (username, site, expected_verdict) — the dataset
├── sites.tsv                  # canonical site → per-tool name + URL pattern
├── synthetic-nonsense.txt     # nonsense usernames + how we generate them
├── derive-ground-truth.py     # regenerates ground-truth.tsv from adler-core/data
├── run.sh                     # orchestrator
├── adapters/                  # per-tool: invoke + parse → normalized verdicts
│   ├── adler.py
│   ├── sherlock.py
│   ├── maigret.py
│   ├── blackbird.py
│   └── snoop.py
├── analyze.py                 # ground-truth × per-tool → RESULTS.md
├── venvs/                     # gitignored: per-tool Python venvs
└── results/                   # gitignored: raw per-run JSON + wall-clock
```

## Honest limits

- The report gives the actual number of labelled cases in the input file.
  This small, deliberately selected dataset cannot estimate accuracy across
  the registry. Using the same pairs for each tool leaves selection bias
  from Adler's own examples in place.
- All tools share the network conditions of the machine that runs the
  harness. A US residential IP gives different numbers than a Frankfurt
  datacenter IP. We do not normalize for this — record your scan source in
  the `RESULTS.md` header.
- Tools have overlapping but non-identical site registries. The harness
  scopes each tool to its supported subset of the canonical site list and
  treats "this tool doesn't know about this site" as missing data, not as a
  recall miss.

## When you publish numbers

Run the harness on your machine, attach the resulting `RESULTS.md` plus a
note of your scan source (residential / datacenter / country / approximate
RTT) when discussing numbers in issues or pull requests.
Add this context manually when sharing results.
