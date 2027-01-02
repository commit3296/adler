# Fast Release · Native build audit

Baseline [c8f28080839d](https://github.com/commit3296/adler/commit/c8f28080839ddbcb3982a59ceb73204a32acf3cb), [artifact rehearsal 52965838034](https://github.com/commit3296/adler/actions/runs/52965838034). All five jobs passed after one capacity cancellation and retry. The signing job was skipped. This single rehearsal measures the archive stage only. A warm-cache speedup and an end-to-end p95 remain unmeasured.

## Where the time went

Seconds per successful job. Cargo time comes from its optimized profile completion line. The archive step **includes** Cargo, unpacked smoke checks and rollback. Web includes Node setup, npm install and build. Job times exclude the cancelled attempt.

| Native job | Web | Cargo | Archive step | Job total | Cargo limit for a 300 s job |
|---|---:|---:|---:|---:|---:|
| [macOS x64](https://github.com/commit3296/adler/actions/runs/52965838034/job/163989587409) | 13 | 1,128 | 1,143 | 1,185 | 243 |
| [Windows x64](https://github.com/commit3296/adler/actions/runs/52965838034/job/163989587292) | 15 | 511 | 522 | 571 | 240 |
| [macOS arm64 retry](https://github.com/commit3296/adler/actions/runs/52965838034/job/163998803658) | 8 | 507 | 513 | 544 | 263 |
| [Linux x64](https://github.com/commit3296/adler/actions/runs/52965838034/job/163989586923) | 5 | 371 | 378 | 412 | 259 |
| [Linux arm64](https://github.com/commit3296/adler/actions/runs/52965838034/job/163989587224) | 4 | 135 | 140 | 157 | 278 |

The final column holds all other job time constant and allows zero seconds for queueing or downstream work. Intel macOS therefore needs at least a **4.64×** Cargo speedup even in that optimistic scenario. Four of five jobs exceed five minutes individually. Sharing the web bundle saves at most 13 seconds on Intel before transfer costs. Measure the extra scheduling dependency before adopting it.

The [unassigned Apple Silicon job](https://github.com/commit3296/adler/actions/runs/52965838034/job/163989587204) overlapped the Intel build. Its replacement started at 12:56:52 UTC, 14 seconds after Intel finished. Reconciliation took 9 seconds and finished at 13:06:13 UTC. Measure from the initial trigger through retries. Adding the cancelled wait to the slowest job would double count overlap. Even with immediate runner allocation, the current Intel build rules out five minutes.

## Evidence from the checkout

- [Release workflow](../.github/workflows/release.yml) builds five targets concurrently, requires native host equality and uses the npm cache. It has no explicit Cargo cache. [PR CI](../.github/workflows/ci.yml) already uses a pinned Rust cache, different flags and development profiles. Measure release cache hits separately. Track the resolved compiler because the action revision selects stable.
- [Cargo profile](../Cargo.toml) uses ThinLTO, one codegen unit, symbol stripping and abort-on-panic. Compile and final link costs need separate measurements. [CLI build script](../adler-cli/build.rs) embeds the Git revision, target, features and version. The server embeds generated web files. Keep workspace outputs and source-only documentation builds out of reusable dependency archives.
- [Locked graph](../Cargo.lock) has `aws-lc-sys 0.48.0` on all five targets. The four `impersonate` builds also include `wreq 6.0.0-rc.31`, `btls-sys 0.5.6` and `bindgen 0.72.1`. The workflow comment naming `boring-sys2` is stale. Linux arm64 uses default features. Hardware and feature differences confound cross-platform timing comparisons.

Reproduce the dependency check from the repository root with cached dependencies. For each target in [the verifier](../scripts/verify_release_set.py), set TARGET to the target triple.

```sh
set -- --features impersonate
if [ "$TARGET" = aarch64-unknown-linux-gnu ]; then set --; fi
cargo tree --offline --locked -p adler-cli --target "$TARGET" -e normal,build \
  --prefix none "$@" | grep -E '^(aws-lc-sys|btls-sys|bindgen|wreq) ' | sort -u
```

## Experiments in order

1. **Split timings.** Keep the locked commands and native smoke coverage. Capture job request, assignment, queue outcome, setup, dependency restore, Cargo timings, link, web, rollback, transfer and cache save. Preserve run and attempt identifiers, exact compiler, SDK, image, profile, features and byte counts. Compare elapsed time through reconciliation alongside total runner minutes.
2. **Measure the ceiling on Intel first.** In an unprivileged rehearsal, compare a clean build with a second build on the same runner that preserves only dependencies. Force all workspace crates to rebuild and verify the CLI metadata and embedded UI. This estimates the best case before remote cache overhead. If even this misses the allocated native budget, start a reserved faster Intel runner trial immediately. Test arm64 queue exposure independently.
3. **Try one dependency cache.** Compare no cache, download-only and compiled third-party dependencies. Key on trust boundary, host, target, compiler, SDK and native toolchain, flags, profile, feature set, manifests and lockfile. Explicitly test cache loss, changed lockfile, changed web assets and changed commit. Compare a compiler cache separately only if timings show remaining reusable work. Record real hits and misses. Include upload, restore and eviction cost.
4. **Test compiler choices only after attribution.** Compare one, eight and sixteen codegen units with ThinLTO unchanged, then vary LTO separately. Evaluate alternate linkers only on supported targets where linking dominates. Reject variants that fail the existing runtime, archive, install, identity or rollback checks. Review binary size and symbol behavior against the unchanged baseline.
5. **Confirm on all targets.** Alternate control and candidate runs for the same SHA on matching images. Separate cold, warm, source-only and dependency-change cohorts. Report every cancellation, timeout, failure and retry. A faster single job qualifies for further testing only when the complete workflow improves. Track full-cycle acceptance independently.

## Trust and recovery

Use pinned actions, isolated workspaces and a trusted writer for any executable cache. Never restore PR-produced binaries into a release job. A cache key alone cannot establish trust. Disable compiled-cache restoration where provenance cannot be enforced. Keep signing credentials out of builders and caches. A miss should fall back to a clean build. Quarantine mismatched entries and stop promotion on any mismatch.

Keep the exact SHA and native host checks, target-specific features, [archive smoke tests](../scripts/release_archive.py), [rollback checks](../scripts/audit_rollback24.py), five independent receipts, reconciliation, tag-bound signature verification and published byte comparison. Require a new build when changing RC version or commit. Follow the [existing rehearsal gates](v0.24.0-rc.1.md) for runtime measurements. Any promotion design must use reviewed stable bytes and account for all earlier preparation time in the full-cycle metric.
