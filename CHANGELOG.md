# Changelog

All notable changes to Adler are documented here.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Adler follows [SemVer](https://semver.org); see the *Versioning &
releases* section of [CONTRIBUTING.md](CONTRIBUTING.md) for the
pre-1.0 bump rules.

## [Unreleased]

### Added

- [Integrate Adler](docs/integrate.md) brings the four client examples
  together with a compatibility table and migration notes for v0.23.0.

- Offline [CLI](docs/v0.24.0-stage03.md), [HTTP](docs/v0.24.0-stage04.md),
  [Rust](docs/v0.24.0-stage05.md) and [MCP](docs/v0.24.0-stage06.md) examples for catalog previews and
  incomplete reports. Existing CLI output formats remain unchanged.

### Changed

- MCP discovery now includes the `catalog_coverage` output schema.
  Unknown, nested and mistyped filters return a tool error with
  `invalid_filter`. Both success and error responses retain JSON text.
  The full diagnostic probes now require `--live` for external requests.
- `POST /api/coverage` returns HTTP 400 with `invalid_filter` for unknown
  or nested filter keys that were previously ignored. Send `{"top":50}`
  instead of `{"filter":{"top":50}}`.
- History listings skip records with conflicting timestamps. Automatic
  cleanup preserves legacy aliases and unversioned imports, which can
  increase disk usage. See [history compatibility](docs/v0.24.0-stage02.md).

### Fixed

- Rust reports now treat conflicting rows as uncertain. Rebuilding a
  report after editing saved rows discards stale evidence and counts.

## [0.23.0](https://github.com/commit3296/adler/compare/v0.22.0...v0.23.0) - 2026-12-29

### Changed

- New native history files use compact JSON. Existing files retain their
  original formatting. Snapshot views without profile evidence avoid
  decoding unrelated records.
- The [quality preview](docs/v0.23.0-stage11.md) now uses schema 3.
  The Markdown tables share their data with the JSON download. The
  previous stable report remains available in schema 2.
- [Paired comparisons](docs/v0.23.0-stage10.md) now retain missing
  outcomes, separate abstentions from errors and check confidence bounds
  across the full panel and each registered stratum.
- [Independent evaluation](docs/v0.23.0-stage09.md) now checks consent,
  review disagreements, related observations and minimum sample sizes.
  No independent observations are available yet.
- [Offline regression checks](docs/v0.23.0-stage08.md) group identical
  historical inputs, require review of changed decisions and test 144
  fictional examples across disjoint directory families.
- [Coverage previews](docs/v0.23.0-stage07.md) now emit schema 2 in
  CLI JSON, Web and MCP. Strict readers must handle the new version and
  five additional fields. Web also reads old schema 1 previews.
  The Rust `Coverage::for_selection` method still emits schema 1.
- CLI and Web distinguish missing results from uncertain observations.
  MCP history propagates the optional `source_interrupted` field.
  Rust callers constructing `ExecutionRow` should supply `false` for
  ordinary completed runs.

- Saved report manifests now use `saved_report_v6_points_v3_timeline_v3`.
  Replay older manifests with their original binary. Native history remains
  schema 5. Private JSON reports retain schema 6 and can include
  `history_directory_skipped` and `execution.source_interrupted`.
  Public redacted exports keep their six fields. Rust struct literals
  need `PersistedScan.source_status`, `ExecutionCounts.source_interrupted`
  and `InvestigationReport.history_directory_skipped`. For an ordinary
  finished scan use `None`, `false` and `None` respectively.
- [Registry review](docs/v0.23.0-stage05.md) distinguishes topic labels
  from geography, attribution, content advisories and operational tags.
  The [pilot](docs/v0.23.0-stage06.md) attributes 25 previously
  unlabelled base revisions to Sherlock. Default unknown upstream
  drops from 304 to 279. Rules, tags and rank cutoffs are unchanged.

### Fixed

- Incomplete imported scans preserve their phase. Conflicting status,
  malformed execution counts, mismatched request subjects and impossible
  disabled-site lists are rejected. History listings skip these files
  without deleting them.
- Padded IDs cannot count as separate valid decisions. Timeline changes
  no longer infer a disappearance across an intervening rule revision.

## [0.22.0](https://github.com/commit3296/adler/compare/v0.21.0...v0.22.0) - 2026-12-29

### Upgrade notes

- Read the [upgrade and rollback guide](https://adler-docs.pages.dev/upgrade-022/)
  before updating saved history, private report readers or MCP clients.

### Added

- [Quality report](docs/v0.22.0-stage11.md) with review backlog,
  evidence expiry, selection counts and paired offline results.

- [Paired offline evaluation](docs/v0.22.0-stage10.md) reports decision
  coverage, abstentions and errors by family, reference class and split.

- [Reviewed synthetic comparison](docs/v0.22.0-stage09.md) with 120 primary
  observations and separate checks for saved results and missing replies.

- [Input-bound offline evaluation](docs/v0.22.0-stage08.md) checks
  payload digests and saved report revisions across four input orders.
  The historical comparison remains reproducible separately.

- [Offline coverage previews](docs/v0.22.0-stage07.md) in CLI, Web and MCP.
  Use `--coverage ru` for Russian or `--coverage --format json` for counts.

- [Registry review](docs/v0.22.0-stage06.md) covering 670 distinct IDs,
  documented origin for 13 local imports and checks for 289 CLI listings.
  Bundled rules, tags and policy decisions are unchanged.

### Changed

- Private report schema 6 distinguishes selected sites from outcome rows.
  New manifests require the schema 6 interpretation. Use the original
  reader for older manifests. History schema 5 and the six redacted
  JSON fields remain compatible. Rust struct literals may need the new
  optional execution context or the interruption flag.

- MCP uses the base catalog. Both CLI transports now reject custom
  catalogs and startup filters before opening. Use tool filters within
  that registry. Registry resources and health checks respect default
  visibility. Web retries reject changed destinations and bundled rule
  identities. Start a new scan if a saved row lacks the required identity.
- Duplicate JSON members invalidate saved inputs and watch baselines.
  Repeated fresh cache keys produce a miss. Conflicting prior revisions
  produce the same `ambiguous_prior` warning in either order.
- History readers and retention checks share up to three helper threads.
  Deletion still requires a fresh check of the file and its contents.
- Automatic retention protects undated and incomplete records and
  inconsistent summaries. Protected records can grow beyond 200 files.
  See [storage and recovery](docs/privacy-retention.md).
- Registry review now checks structured evidence, explicit subject
  rosters and dated cohort fingerprints. See the
  [offline comparison](docs/v0.22.0-integrity.md).

## [0.21.0](https://github.com/commit3296/adler/compare/v0.20.0...v0.21.0) - 2026-12-28

### Upgrade notes
- Read the [upgrade guide](https://adler-docs.pages.dev/upgrade-021/) before migrating saved scans or updating API clients.

### Added
- An aggregate quality report separates registry coverage, rule validation,
  regression checks, synthetic outcomes and local history performance.

### Changed
- History lists and reports can use up to three additional reader threads
  across requests. They retain the existing JSON format and revision rules.
- Inconclusive checks now include a reason. Rust consumers should handle
  `InconclusiveEvidence`, `InvalidInput` and `UnknownHistorical`. CSV uses
  stable reason codes. MCP scan rows add `reason_code` and `reason_category`.
- Web and MCP expose distinct-site execution counts. An interrupted scan
  keeps partial results. Unknown saved reasons remain private diagnostics
  and cannot support a definite verdict.
- Saved history flags ambiguous and invalid observations. Row totals and
  distinct definite sites are separated on affected private reports.
  Replay uses points model 3 and timeline interpretation 2.
- Bundled observations carry optional rule provenance. Cache v2 checks
  eligibility before reuse. The first fresh write replaces v1 entries.
- Remote HTTP templates and unsupported constraints return uncertainty
  before dispatch. The default catalog keeps 2,205 entries, including
  645 blocked by these policies. See the [review](docs/v0.21.0-registry-review.md).
- Rust consumers should update struct literals for optional fields and
  handle three additional reasons, `invalid_saved_outcome`,
  `unsupported_constraint` and `plaintext_blocked`. See the
  [development notes](docs/v0.21.0-alpha.md) for compatibility and limits.

## [0.20.0](https://github.com/commit3296/adler/compare/v0.19.0...v0.20.0) - 2026-12-28

### Upgrade notes
- Read the [migration guide](docs/v0.20.0-migration.md) before switching
  writers. Keep schema 5 history and back up the originals. Rebuild Rust
  consumers to account for added fields and updated score labels.
- JSON remains the only shipped history store. The [SQLite trial](docs/v0.20.0-index.md)
  runs separately. See the [candidate checks](docs/v0.20.0-rc.1.md)
  for test results and outstanding release work.

### Changed
- Saved CLI, Web and MCP reports share a source revision and one interpretation
  of totals and timestamps. Unknown dates are excluded from timelines.
- Verdict scores use points. Verification stays unknown. Access mode and
  prior observations no longer increase scores. See the
  [upgrade notes](docs/v0.20.0-alpha.md) for JSON and Rust API changes.

### Fixed
- Concurrent edits detect stale revisions. Web shows failed writes and
  preserves a result for export. Watch reports damaged baselines and
  publishes replacements atomically.
- Web drops stale callbacks after navigation and settles resumed queues
  and cancelled subscriptions.

### Added
- [Private replay manifests, redacted summaries and EN/RU report views](docs/v0.20.0-beta.md).
  Inspect local storage with `--inventory` and `--cleanup-preview` or run
  a session with `--ephemeral`.
- Track stable registry IDs, aliases and rule revisions for both sources.
- Bound outstanding work, replay unseen stream rows by cursor and reuse
  validated history metadata during retention.
- Pin v0.19.0 quality artifacts, verify metadata against source files
  and check offline invariants independently of synthetic vote labels.

## [0.19.0](https://github.com/commit3296/adler/compare/v0.18.0...v0.19.0) - 2026-12-28

### Breaking changes and upgrade notes
- Update clients to handle terminal cancellation and HTTP 429. Upgrade
  all processes sharing a cache together. Keep existing schema 5 history.
  Review custom registry metadata before upgrading.

### Added
- A [local Web benchmark](https://github.com/commit3296/adler/blob/v0.19.0/bench/runtime/README.md) compares startup,
  history reads, graceful shutdown, CPU time and peak memory with v0.18.0.

### Fixed
- Support API documentation checks in a source-only checkout without
  requiring generated Web files. Release builds still embed the frontend.
- Enable TLS on the WebSocket dependency used by chromiumoxide. Previously
  Cargo enabled TLS on a separate copy, leaving secure connections without it.
- Bundled registry merges preserve restrictions on overlapping entries
  and canonical targets. Eight additional entries are hidden by default.
  The default list has 2,205 entries. All 2,246 enabled entries remain available.
- Offline scoring rejects malformed and duplicate cases and reports missing
  results, class coverage and timing support. CI compares each synthetic
  verdict against the reviewed v0.18.0 baseline and verifies report inputs.
- CLI, Web and MCP validate saved history consistently. Duplicate scan IDs
  cannot increase confidence. Invalid neighbors no longer hide valid results.
- Saved reports stop at the selected scan. Diffs, timelines and watch mode
  require an explicit negative before reporting a removal.
- Concurrent cache writers preserve disjoint updates. Clearing the cache
  prevents older handles from restoring cleared results.
- The Web server rejects excess active work with HTTP 429. Cancelled scans
  wake waiters, end event streams and keep partial results out of saved history.

### Changed
- Refresh Rust, fuzz, Web and CI dependencies while keeping Rust 1.88
  and SolidJS 1.x. See the [dependency review](https://github.com/commit3296/adler/blob/v0.19.0/docs/v0.19.0-dependencies.md).
- The schema and Rust registry loader enforce the same metadata rules
  before merging. Older custom registries may need to remove explicit
  nulls, trim and deduplicate tags or supply reasons for disabled rows.
  See [migration notes](https://github.com/commit3296/adler/blob/v0.19.0/docs/v0.19.0-registry.md#metadata-compatibility).
- Clients should handle the terminal `cancelled` status and SSE event.
  MCP history exposes creation times and a skipped-file count. See the
  [compatibility notes](https://github.com/commit3296/adler/blob/v0.19.0/docs/v0.19.0-roadmap.md#implementation-status-unreleased).

## [0.18.0](https://github.com/commit3296/adler/compare/v0.17.0...v0.18.0) - 2026-12-27

### Changed
- Release archives and crates include license texts and registry attribution.
  The core package declares MIT for the code and CC BY-SA 4.0 for the
  supplementary dataset. Windows binstall uses the ZIP archive.
- Manual platform builds produce unsigned CI artifacts. Published releases
  verify signatures for all five platforms before upload.
- The saved report schema remains at version 5. Legacy histories remain readable.

### Fixed
- Changing filters during a scan keeps carried results in the final
  event and saved history. Reports preserve disabled-site counts across
  restarts. Existing files with missing rows remain unchanged.
- History cleanup skips reading file contents until the limit is exceeded.
  It preserves corrupt files, mismatched IDs, symlinks and future schemas.
  Equal timestamps are ordered by scan ID.
- Result names and tags accept Enter and Space independently. The name
  button exposes the expanded state to assistive technology.
- Web and MCP now honor `--scans-dir`. Set it on both processes to share
  a custom history. The default directory and existing files are unchanged.
- Dialogs keep keyboard focus and return it on close. Escape closes Access
  and Compare before it can interrupt work. History controls remain usable
  on narrow screens and with keyboard navigation.
- Registry quality comparisons reject incomplete metadata and distinguish
  changes to the audit code from changes in the registry.

## [0.17.0](https://github.com/commit3296/adler/compare/v0.16.0...v0.17.0) - 2026-12-27

### Migration
- **Breaking** — persisted scans and investigation reports move from
  schema 3 to 5. Update readers before importing new exports. Treat
  `cloudfront_challenge` and `client_challenge` as uncertain results.
- Rust consumers must handle `CloudfrontChallenge` and `ClientChallenge`
  in exhaustive matches on `UncertainReason`, and `ClientChallenge`
  in matches on `ProtectionKind`.
- Building from a checkout requires Rust 1.88 or later and a built Web UI.
  See [the build instructions](README.md#build--run).

### Security
- Update Rust and JavaScript dependencies, including the MCP SDK
  (`rmcp` 3.17). Audit both the main and fuzz lockfiles without
  relying on GitHub issue creation.

### Added
- *(registry)* classify generic browser client challenges as
  `client_challenge` and add structured `client-challenge` protection
  metadata for PyPI.
- *(registry)* classify CloudFront edge blocks as
  `cloudfront_challenge`.
- *(doctor)* add `--browser-matrix` to compare protected known-present
  probes through the configured access path and a raw/no-browser baseline.
- *(browser)* add a sanitized FlareSolverr health probe used by CLI
  diagnostics.

### Changed
- *(registry)* require operator sessions for Instagram, Replit and Weibo.
- *(registry)* update npm and Twitter checks and require exact username
  evidence for Stack Overflow.
- *(registry)* remove CodePen's status-only `Found` rule after endpoint
  research confirmed no stable public exact-evidence profile API.
- *(registry)* move Roblox to the public username-validation endpoint and
  bound usernames to the API's accepted shape.
- *(registry)* require exact JSON username evidence for Docker Hub,
  Keybase, and dev.to API probes.
- *(docs)* clarify that protected-service browser support uses
  operator-provided backends and does not embed stealth/CAPTCHA bypass logic.

### Fixed
- *(browser)* use an isolated temporary Chrome profile for each local
  browser backend instance, avoiding `SingletonLock` conflicts during
  parallel protected-service doctor/research runs.
- *(browser)* classify rendered challenge shells before registry signals run,
  preventing WAF/CAPTCHA pages from becoming status-only `Found` results.
- *(registry)* require Kaggle's exact `og:username` marker instead of weak
  status-only profile detection.
- *(doctor)* keep protection suggestions informational.
- *(build)* build the embedded Web UI before compiling the Docker image
  and the scheduled registry check.
- *(registry)* park the stale WMN `Bluesky 1` duplicate so `--only Bluesky`
  scans only the canonical public API probe.

## [0.16.0](https://github.com/commit3296/adler/compare/v0.15.1...v0.16.0) - 2026-06-18

### Added
- add Reddit JSON username signal
- add Pinterest oEmbed username evidence

## [0.15.1](https://github.com/commit3296/adler/compare/adler-mcp-v0.15.0...adler-mcp-v0.15.1) - 2026-06-18

### Fixed
- restore TikTok detection via oEmbed

### Fixed
- *(registry)* restore TikTok detection through its public oEmbed endpoint
  instead of the JS-only profile shell.

## [0.15.0](https://github.com/commit3296/adler/compare/adler-mcp-v0.14.1...adler-mcp-v0.15.0) - 2026-06-18

### Added
- add opt-in avatar hashing signal

### Added
- *(identity graph)* add opt-in CLI avatar perceptual hashing with
  bounded image fetches, derived `avatar_hash` evidence, and weak
  identity-cluster support.

### Changed
- *(identity graph)* switch new avatar perceptual hashes to `dhash64_v1`,
  run CLI avatar hashing with bounded concurrency, and add contract
  coverage for avatar hash evidence and cluster reasons.

## [0.14.1](https://github.com/commit3296/adler/compare/adler-mcp-v0.14.0...adler-mcp-v0.14.1) - 2026-06-17

### Added
- add historical cluster co-occurrence

### Added
- *(core/server/mcp)* add historical co-occurrence as a read-time
  identity-cluster support signal.
- *(security)* add cargo-fuzz seed targets and repository security
  operations documentation.

### Changed
- *(security)* pin CI and Docker supply-chain inputs, remove unpinned
  workflow pip installs, and expand Dependabot coverage.

## [0.14.0](https://github.com/commit3296/adler/compare/adler-mcp-v0.13.0...adler-mcp-v0.14.0) - 2026-06-12

### Added
- *(mcp)* expose investigation reports ([#104](https://github.com/commit3296/adler/pull/104))
- *(cli)* add html investigation reports ([#102](https://github.com/commit3296/adler/pull/102))
- add historical confidence overlay ([#101](https://github.com/commit3296/adler/pull/101))

### Added
- *(cli)* support self-contained HTML investigation reports with
  `--report-scan --report-format html`.
- *(server/web)* expose investigation report exports through
  `/api/scan/:id/report` and finished-scan Web download controls.
- *(mcp)* expose investigation reports through `get_investigation_report`
  and `adler://reports/{id}`.

## [0.13.0](https://github.com/commit3296/adler/compare/adler-mcp-v0.12.3...adler-mcp-v0.13.0) - 2026-06-12

### Added
- *(core)* add exact username evidence ([#98](https://github.com/commit3296/adler/pull/98))
- *(mcp)* expose identity clusters and evidence ([#85](https://github.com/commit3296/adler/pull/85))
- *(mcp)* expose watchlist summary resource ([#74](https://github.com/commit3296/adler/pull/74))
- *(mcp)* expose scan timelines
- *(server)* expose scan timelines API
- *(server)* add scan timeline model
- *(core)* add watchlist schedule model
- *(core)* add watchlist config model
- *(mcp)* expose scan diffs
- *(server)* version persisted scan artifacts
- surface confidence across CLI web and MCP
- *(core)* add profile evidence and confidence models

### Added
- *(identity graph)* expose evidence, confidence, identity clusters, timelines,
  and investigation reports across CLI, Web API, Web UI, and MCP surfaces where
  applicable.
- *(cli)* support JSON investigation reports with
  `--report-scan --report-format json`.

### Changed
- *(hardening)* add public JSON/Web/MCP contract snapshots, Web UI smoke
  coverage, and large scan artifact performance checks for Phase 8 release
  readiness.

### Docs
- document identity graph privacy and retention expectations, including
  evidence access metadata, local scan ids, and Markdown/JSON report outputs.
- add README guidance for evidence, confidence, identity clusters, and
  investigation reports.

## [0.12.3](https://github.com/commit3296/adler/compare/adler-mcp-v0.12.2...adler-mcp-v0.12.3) - 2026-06-08

### Added
- surface disabled site matches across web and MCP
- *(cli)* derive Reddit session from OAuth credentials
- *(registry)* enable Reddit OAuth session probe

### Added
- *(bench)* add a real-network Adler vs Sherlock benchmark harness

### Changed
- *(docs)* document web UI smoke checks and MCP `top` rank-ceiling semantics
- *(docs)* add a cross-surface filter contract for CLI, web/API, and MCP
- *(ci)* run Adler web unit tests alongside typecheck/build/smoke
- *(core)* update optional impersonate transport to wreq 6

### Fixed
- *(security)* remove RustSec-flagged lru 0.13 from the impersonate dependency graph
- *(web)* clear stale per-site lookup state when refiltering a running scan

## [0.12.2](https://github.com/commit3296/adler/compare/adler-mcp-v0.12.1...adler-mcp-v0.12.2) - 2026-06-08

### Added
- *(mcp)* preserve error source chains in tool/resource responses

### Changed
- *(mcp)* hoist sites Arc out of scan_batch username loop

### Fixed
- *(mcp)* render_prompt single-pass substitution avoids re-entrant expansion

## [0.12.1](https://github.com/commit3296/adler/compare/adler-mcp-v0.12.0...adler-mcp-v0.12.1) - 2026-06-06

### Added
- *(mcp)* HTTP+SSE transport via Streamable HTTP
- *(mcp)* prompts surface — investigate / audit / correlate workflows
- *(mcp)* resources surface — registry + scans
- *(mcp)* scan_username + scan_batch + doctor_check + get_scan_history tools
- *(mcp)* adler-mcp crate + --mcp stdio server with list_sites tool
- *(server)* per-scan egress subset selection (phase 6b)
- *(server)* read-only access engine view + transport telemetry in SPA (phase 6a)
- *(core)* escalation router + transport telemetry (access engine phase 4)
- *(core)* impersonate transport behind the `impersonate` Cargo feature (phase 2)
- operator session injection for login-walled sites (access engine phase 5)
- *(cli)* --proxy-pool egress config for geo routing (phase 3)
- *(cli)* [**breaking**] include WhatsMyName tranche by default, rename flag to --no-wmn
- *(registry)* opt-in WhatsMyName tranche as CC-BY-SA registry
- *(browser)* raw async CDP client unblocks Browserbase backend

### Fixed
- *(mcp)* drop too-long keyword for crates.io publish
- *(ci)* pin scorecard-action; replace broken docs badge
- *(browser)* document Browserbase/chromiumoxide incompatibility

## [0.12.0](https://github.com/commit3296/adler/compare/adler-mcp-v0.11.7...adler-mcp-v0.12.0) - 2026-06-06

### Added
- *(mcp)* HTTP+SSE transport via Streamable HTTP
- *(mcp)* prompts surface — investigate / audit / correlate workflows
- *(mcp)* resources surface — registry + scans
- *(mcp)* scan_username + scan_batch + doctor_check + get_scan_history tools
- *(mcp)* adler-mcp crate + --mcp stdio server with list_sites tool
- *(server)* per-scan egress subset selection (phase 6b)
- *(server)* read-only access engine view + transport telemetry in SPA (phase 6a)
- *(core)* escalation router + transport telemetry (access engine phase 4)
- *(core)* impersonate transport behind the `impersonate` Cargo feature (phase 2)
- operator session injection for login-walled sites (access engine phase 5)
- *(cli)* --proxy-pool egress config for geo routing (phase 3)
- *(cli)* [**breaking**] include WhatsMyName tranche by default, rename flag to --no-wmn
- *(registry)* opt-in WhatsMyName tranche as CC-BY-SA registry
- *(browser)* raw async CDP client unblocks Browserbase backend

### Fixed
- *(ci)* pin scorecard-action; replace broken docs badge
- *(browser)* document Browserbase/chromiumoxide incompatibility

## [0.11.7](https://github.com/commit3296/adler/compare/v0.11.6...v0.11.7) - 2026-06-04

### Fixed
- *(doctor)* guard discover_known_present against too-permissive sites

## [0.11.6](https://github.com/commit3296/adler/compare/v0.11.5...v0.11.6) - 2026-06-03

### Added
- *(cli)* --doctor --suggest-extract for OG-derived extract blocks
- *(cli)* extend --apply to known_present suggestions

## [0.11.5](https://github.com/commit3296/adler/compare/v0.11.4...v0.11.5) - 2026-06-03

### Added
- *(web)* mid-scan refilter — cancel + restart with overlap

## [0.11.4](https://github.com/commit3296/adler/compare/v0.11.3...v0.11.4) - 2026-06-03

### Added
- *(cli)* grouped --help, long --version, man page, cookbook

## [0.11.3](https://github.com/commit3296/adler/compare/v0.11.2...v0.11.3) - 2026-06-03

### Fixed
- *(ci)* pin scorecard-action; replace broken docs badge

## [0.11.2](https://github.com/commit3296/adler/compare/v0.11.0...v0.11.2) - 2026-06-02

### Added
- *(cli)* doctor --fix --apply patches sites.json in place

## [0.11.1](https://github.com/commit3296/adler/compare/v0.11.0...v0.11.1) - 2026-06-02

### Added
- *(cli)* doctor --fix --apply patches sites.json in place

## [0.11.0](https://github.com/commit3296/adler/compare/v0.10.0...v0.11.0) - 2026-06-01

### Added
- *(server)* per-scan egress subset selection (phase 6b)
- *(server)* read-only access engine view + transport telemetry in SPA (phase 6a)
- *(core)* escalation router + transport telemetry (access engine phase 4)

## [0.10.0](https://github.com/commit3296/adler/compare/v0.9.0...v0.10.0) - 2026-05-31

### Added
- *(core)* impersonate transport behind the `impersonate` Cargo feature (phase 2)
- operator session injection for login-walled sites (access engine phase 5)

### Fixed
- *(server)* axum 0.8.9 compat — KeepAliveStream return type, {param} route syntax

## [0.9.0](https://github.com/commit3296/adler/compare/v0.8.3...v0.9.0) - 2026-05-29

### Added
- *(cli)* --proxy-pool egress config for geo routing (phase 3)
- *(core)* per-site access policy + egress pool with geo routing (phase 3 core)

## [0.8.3](https://github.com/commit3296/adler/compare/v0.8.2...v0.8.3) - 2026-05-29

### Added
- *(web)* multi-username batch scanning

## [0.8.2](https://github.com/commit3296/adler/compare/v0.8.1...v0.8.2) - 2026-05-28

### Added
- *(web)* not-found view, loading skeletons, and a boot preloader for smoother state transitions
- *(web)* persistent footer, About panel, dynamic page title, and meta/SEO tags

## [0.8.1](https://github.com/commit3296/adler/compare/v0.8.0...v0.8.1) - 2026-05-27

### Added
- *(cli)* friendly quickstart when run without arguments
- *(cli)* --web flag launches the embedded HTTP API + SPA

## [0.8.0](https://github.com/commit3296/adler/compare/v0.7.0...v0.8.0) - 2026-05-27

### Added
- *(browser)* FlareSolverr backend for operator-provided Cloudflare browser paths (R4)
- *(cli)* --top N ranking with curated popularity seed (R11)
- *(site)* disabled flag + source field for mirrors (R8)

### Refactor
- *(cli)* [**breaking**] remove TUI in favour of upcoming web UI

## [0.7.0](https://github.com/commit3296/adler/compare/v0.6.0...v0.7.0) - 2026-05-27

### Added
- *(site)* structured protection field with kind enum (R3)
- *(site)* POST request support with templated body (R14)
- *(site)* strip_bad_char username normalisation (R9)

### Changed
- *(client)* HEAD-only probe when no signal needs the body (R13)

## [0.6.0](https://github.com/commit3296/adler/compare/v0.5.0...v0.6.0) - 2026-05-26

### Added
- *(cli)* [**breaking**] include WhatsMyName tranche by default, rename flag to --no-wmn

### Chore
- *(registry)* [**breaking**] prune 570 sites surfaced by 2026-05-26 doctor run

## [0.5.0](https://github.com/commit3296/adler/compare/v0.4.0...v0.5.0) - 2026-05-26

### Added
- *(registry)* opt-in WhatsMyName tranche as CC-BY-SA registry
- *(registry)* import Maigret sites and engines (439 -> 2558)
- *(site)* [**breaking**] engine inheritance system for shared signatures

## [0.4.0](https://github.com/commit3296/adler/compare/v0.3.2...v0.4.0) - 2026-05-26

### Added
- [**breaking**] hide NSFW sites behind opt-in --nsfw flag
- *(registry)* import 26 response_url sites from upstream Sherlock
- *(site)* per-site regex_check skips probes for invalid usernames
- *(ban)* detect WAF challenge pages via Sherlock-curated body fingerprints

### Fixed
- *(security)* defuse shell-interpolation attack in validate-sites.yml

## [0.3.2](https://github.com/commit3296/adler/compare/v0.3.1...v0.3.2) - 2026-05-26

### Added
- *(doctor)* --suggest-known-present probes a pool to heal stale entries

## [0.3.1](https://github.com/commit3296/adler/compare/v0.3.0...v0.3.1) - 2026-05-24

### Added
- *(doctor)* route --doctor --fix through browser backend for bot-protected sites

## [0.3.0](https://github.com/commit3296/adler/compare/v0.2.1...v0.3.0) - 2026-05-24

### Added
- [**breaking**] allow multiple known_present usernames per site for doctor

## [0.2.1](https://github.com/commit3296/adler/compare/v0.2.0...v0.2.1) - 2026-05-24

### Fixed
- *(registry)* use torvalds, not "instagram", as Instagram known_present

## [0.2.0] — 2026-05-24

### Added

- **Browser backend for bot-protected sites.** Sites tagged
  `bot-protected` (Instagram, X/Twitter, …) can now be routed through
  a real headless Chrome that runs JS, accepts cookies, and returns
  the final post-render DOM. Two transports:
  - `--browser-backend local` — launches Chrome on the host via
    `chromiumoxide`. Free; needs Chrome installed.
  - `--browser-backend browserbase` — opens a remote session on
    [Browserbase](https://browserbase.com) and drives it over CDP.
    Pay per session-minute; residential / mobile IPs and
    anti-fingerprint baked in. Reads `ADLER_BROWSERBASE_API_KEY` and
    `ADLER_BROWSERBASE_PROJECT_ID` from the environment.
  - `--browser-budget N` (default 50) caps how many fetches a single
    scan may route through the browser; remaining bot-protected
    sites fall back to `Uncertain(BrowserBudget)`.
- **Raw async CDP client** (`adler-core::browser::cdp::CdpClient`).
  Both maintained Rust CDP libraries deadlock against Browserbase's
  remote-attach semantics; the in-tree client is the only path that
  works. See `adler-core/src/browser/cdp.rs` and
  [issue #5](https://github.com/commit3296/adler/issues/5) for the
  diagnosis.
- **Per-site request headers** via a new `request_headers` field on
  `Site` (serde-default, so existing entries are unchanged). Browser
  backends apply them through `Network.setExtraHTTPHeaders` and
  `Network.setUserAgentOverride` before navigation. Required for
  JSON APIs that gate on caller identity rather than IP.
- **Twitter detection** (`x.com`) via the canonical profile page +
  react-testid signals (`data-testid="primaryColumn"` for found,
  `data-testid="mask"` for not-found). Browser-backend required.
- **Instagram detection** through the `web_profile_info` JSON
  endpoint with `X-IG-App-ID` + a Chrome `User-Agent`. Existing
  account → 200 + profile JSON containing `"is_verified"`; missing
  account → HTTP 404. Sherlock and Maigret both detect Instagram
  via broken third-party mirrors; this is the working path.
- **Detection-rate section in the README** with validated numbers
  for datacenter (65%, 272/416) and US residential
  (71%, 295/416) scans.
- **crates.io / docs.rs badges** in the README; refreshed `Install`
  section.

### Changed

- **BREAKING.** `BrowserBackend::fetch` signature changed from
  `fetch(url, timeout)` to
  `fetch(url, headers: &BTreeMap<String, String>, timeout)`. Custom
  backend impls (downstream of `adler-core`) need to take the extra
  parameter; pass `&BTreeMap::new()` to preserve the old behaviour.
- **Registry hygiene** — refreshed ~12 stale `known_present`
  usernames (Bitwarden Forum, Ask Fedora, Archive of Our Own,
  BitBucket, Duolingo, Gravatar, ImgUp.cz, Kick, Kongregate,
  Opensource, Xbox Gamertag, moikrug); dropped two non-discriminating
  signals.
- **Pruned `bot-protected` tag** — Snapchat and TikTok detect
  cleanly through a residential IP, so they no longer need a browser.
- **Dependency bumps** — `reqwest 0.12 → 0.13`; relaxed the
  `=`-version pins on `scraper` / `wiremock` now that CI is on a
  Clippy that accepts `let`-chains; `actions/checkout 4 → 6`,
  `actions/upload-artifact 4 → 7`, four other cargo-group bumps.

### Removed

- Three too-permissive site signatures
  (`Replit.com`, `RedTube`, `YouPorn`) that fired Found on a
  nonsense username during the residential validation pass.

### Fixed

- Clippy 1.95 lints across the new browser / CDP code (manual
  let-else, future-not-send, redundant pass-by-value, double
  `#[must_use]`, doc-markdown, etc.).

### Migration

If you build on top of `adler-core` and implement `BrowserBackend`
yourself, change:

```rust
async fn fetch(&self, url: &Url, timeout: Duration) -> Result<RenderedPage>
```

to:

```rust
async fn fetch(
    &self,
    url: &Url,
    headers: &std::collections::BTreeMap<String, String>,
    timeout: Duration,
) -> Result<RenderedPage>
```

Pass `&BTreeMap::new()` from callers that don't need custom headers.

## [0.1.0] — 2026-05-23

Initial public release.

[Unreleased]: https://github.com/commit3296/adler/compare/v0.23.0...HEAD
[0.2.0]: https://github.com/commit3296/adler/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/commit3296/adler/releases/tag/v0.1.0
