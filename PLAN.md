# Adler — roadmap

OSINT username search across many sites. Successor to Sherlock, written
in Rust. Goals: higher recall and lower false-positive rate than a
single-shot status check, data-driven and self-healing site signatures,
modern terminal UX, AI-agent-ready surface.

> **Where to read what.** The [README](README.md) is the user-facing
> entry point. The [CHANGELOG](CHANGELOG.md) is the source of truth for
> what shipped, by version — every entry below labelled "shipped"
> resolves to a CHANGELOG section. This file is the forward-looking
> *roadmap*: where we are now, what's open next, and what's been
> investigated and parked. Detail belongs in CHANGELOG; intent belongs
> here.

---

## Now

The [v0.23.0 release](https://github.com/commit3296/adler/releases/tag/v0.23.0)
adds coverage schema 2, checks saved request consistency and updates
replay compatibility. See the [upgrade guide](https://adler-docs.pages.dev/upgrade-023/)
and [release notes](CHANGELOG.md).

The v0.23.0 workspace contains four crates.

- **`adler-core`** owns the registry, scan engine, evidence, confidence
  scoring, identity clusters and investigation reports. The base registry
  has 1,837 enabled and 63 disabled entries. The WhatsMyName supplement
  has 673 enabled and 2 disabled entries. These are pre-merge counts.
  Removing 264 overlaps leaves 2,246 enabled entries. Default filters list
  2,213 in v0.18.0 and 2,205 from v0.19.0 through v0.23.0.
  In v0.23.0, policy blocks 645 default entries before input-specific
  checks, leaving at most 1,560 eligible. MCP defaults to the base list.
  See [registry health baselines](docs/registry-health-baselines.md)
  for dated measurements and their limitations.
- **`adler-cli`** provides the `adler` executable, registry diagnostics,
  and JSON and HTML reports.
- **`adler-server`** serves the HTTP API and embedded SolidJS UI. It
  streams results over SSE and stores completed scans for later review.
- **`adler-mcp`** exposes tools, resources and prompts over stdio and
  Streamable HTTP. See the [MCP examples](adler-mcp/examples/README.md).

## Release and compatibility

Build the UI before compiling a checkout. The server embeds
`adler-server/web/dist` at compile time. See [CONTRIBUTING.md](CONTRIBUTING.md)
for the local checks. Pushes to main can update a Release PR. A maintainer
dispatches release-plz on the reviewed main SHA to publish the crates in
dependency order. The CLI owns the workspace tag and GitHub Release.
The release workflow then builds and signs platform archives.

Version 0.17 moves both persisted scans and investigation reports from
schema 3 to 5. Keep legacy data readable and document new enum variants
in the [changelog](CHANGELOG.md) before publishing.

## Next release

The [v0.23.0 roadmap](docs/v0.23.0-roadmap.md) starts with the
[core](docs/v0.23.0-core-audit.md), [registry](docs/v0.23.0-registry-audit.md),
[coverage](docs/v0.23.0-coverage-audit.md) and
[accuracy](docs/v0.23.0-accuracy-audit.md) audits of v0.22.0.
[Stage 01](docs/v0.23.0-stage01.md) freezes the measurement contract.
[Execution](docs/v0.23.0-stage02.md) and [history](docs/v0.23.0-stage03.md)
fixes are implemented locally. [Origins](docs/v0.23.0-stage04.md) and
[tag roles](docs/v0.23.0-stage05.md) have reproducible review receipts.
[Stage 06](docs/v0.23.0-stage06.md) attributes 25 revisions.
All 25 still lack non-source tags. [Stage 07](docs/v0.23.0-stage07.md)
explains rank exclusions and static blocks across CLI, Web and MCP.
[Stage 08](docs/v0.23.0-stage08.md) checks 144 fictional controls and
requires review of each changed historical decision.
[Stage 09](docs/v0.23.0-stage09.md) records an empty panel, a sampling
design and the consent and review checks. Independent accuracy remains
unknown. [Stage 10](docs/v0.23.0-stage10.md) records identical decisions
on fictional inputs. The blind partition remains unopened. The independent
comparison has insufficient evidence for a gain claim.
[Stage 11](docs/v0.23.0-stage11.md) generates the schema 3 preview and
its tables. The documentation site still serves the stable v0.22.0 report.
[Stage 12](docs/v0.23.0-rc.1.md) rehearses release and rollback. Stable approval is pending.

## Release checks

The [v0.22.0 roadmap](docs/v0.22.0-roadmap.md) prioritizes reliable
catalog boundaries, saved decisions and measurable registry quality.
[Stages 01–05](docs/v0.22.0-integrity.md) have local regression coverage.
The [stage 06 review](docs/v0.22.0-stage06.md) traces 670 distinct IDs.
[Stage 07](docs/v0.22.0-stage07.md) adds coverage previews and private
execution counts across clients. [Stage 08](docs/v0.22.0-stage08.md) binds each
observation to its input. [Stage 09](docs/v0.22.0-stage09.md) freezes 120 synthetic
observations from 40 fictional directories. [Stage 10](docs/v0.22.0-stage10.md)
found no decision regressions or evidence of higher accuracy.
[Stage 11](docs/v0.22.0-stage11.md) prepares a versioned quality preview.
[Stage 12](docs/v0.22.0-rc.1.md) closed with five native builds and 36/36
history performance checks on the stable commit. See the [release decision](https://github.com/commit3296/adler/pull/236).

- [Core and retention audit](docs/v0.22.0-core-audit.md)
- [Catalog scope across clients](docs/v0.22.0-scope-audit.md)
- [Registry lineage and validation](docs/v0.22.0-registry-audit.md)
- [Evaluation integrity and accuracy](docs/v0.22.0-evaluation-audit.md)

The [v0.21.0 roadmap](docs/v0.21.0-roadmap.md) records the previous cycle.
The [history performance budget](docs/v0.21.0-history-optimization.md)
is tracked per release with dedicated-host measurements.

The [v0.20.0 plan](docs/v0.20.0-roadmap.md) and
[index experiment](docs/v0.20.0-index.md) remain historical references.

Keep the [registry reliability](docs/registry-reliability-roadmap.md)
and [identity graph](docs/identity-graph-roadmap.md) plans for follow-up.
Keep partial measurements separate from full coverage claims.

## Honest limits (investigated, deferred)

Structurally unscrapable for anonymous OSINT until something changes
upstream. Entries that still have no honest opt-in path stay parked
with `disabled: true` + per-site `disabled_reason` in `sites.json` so
the doctor stops flagging them every night.

- **Reddit** — 403s anonymous requests since the 2023 API restriction.
  Adler now routes through `oauth.reddit.com` only when the operator
  supplies a `reddit` session with an OAuth bearer token; CLI startup can
  derive that session from `REDDIT_CLIENT_ID` / `REDDIT_CLIENT_SECRET`
  via Reddit's app-only client-credentials flow.
- **TikTok canonical pages** — JS-rendered SPA has the same hydration
  problem, but the public oEmbed endpoint distinguishes present vs
  absent users and is the enabled registry path.
- **Pinterest canonical pages** — JS-rendered shell has the same
  hydration problem, but the public oEmbed endpoint distinguishes
  present vs absent users and is the enabled registry path.
- **Threads**, **Facebook** — public profile pages exist for a handful
  of Meta-special-cased accounts (`@zuck`); every normal username
  redirects to a login wall. Indistinguishable from a missing user.
- **Spotify**, **Steam (by id)** — datacenter-IP-too-permissive: the
  URL returns 200 for arbitrary strings. Re-enableable with a tighter
  body marker authored from a clean IP, but the current signal can't
  be salvaged from datacenter network conditions.

## Trajectory

One line per release showing direction-of-travel. CHANGELOG.md has
the per-commit detail.

- **v0.1** (2026-05-23) — initial public release. Phases 0–4
  (workspace, MVP detection, reliability, enrichment + correlation,
  UX). 411 sites.
- **v0.2** — browser backends (`chromiumoxide` local + Browserbase
  cloud) for bot-protected sites; in-tree async CDP client.
- **v0.3** — multi-`known_present` defensive doctor;
  `--suggest-known-present`; browser-aware `--fix`.
- **v0.4** — NSFW opt-in; `regex_check` username gate; WAF-challenge
  ban detection.
- **v0.5** — engine inheritance for shared forum signatures; Maigret
  import (439 → 2558 sites); opt-in WhatsMyName tranche behind a
  separate registry file.
- **v0.6** — WhatsMyName tranche default-on (`--no-wmn` to opt out);
  doctor-driven prune of 570 sites.
- **v0.7** — structured `protection` field with kind enum; POST body
  templates; `strip_bad_char` username normalisation; HEAD-only probe
  when the signal doesn't need a body.
- **v0.8** — `--web` flag launches embedded HTTP API + SolidJS SPA;
  TUI retired; FlareSolverr backend; `--top N` ranking with curated
  popularity seed; multi-username batch in the SPA.
- **v0.9** — Access engine phase 3: per-site access policy + egress
  pool with geo routing; `--proxy-pool` config.
- **v0.10** — Access engine phase 2 (impersonate transport via
  `wreq`) + phase 5 (operator session injection for login-walled
  sites).
- **v0.11** — Access engine phase 4 (escalation router + transport
  telemetry) + phase 6 (read-only access view + per-scan egress
  subset in the SPA); `--doctor --fix --apply` atomic rewrite;
  `--suggest-extract` + `--suggest-known-present --apply`; URL+signals
  uniqueness check at load time; mid-scan refilter; structured
  `--format json|ndjson` doctor output; nightly doctor → auto-PR
  workflow; registry hygiene rounds (66 entries disabled with reasons
  across dedup + Honest Limits).
- **v0.12** — MCP server over stdio and Streamable HTTP.
- **v0.13** — profile evidence, identity clusters and scan timelines.
- **v0.14** — historical confidence and HTML investigation reports.
- **v0.15** — opt-in avatar hashing.
- **v0.16** — Reddit and Pinterest evidence updates.
- **v0.17** — challenge classification, isolated local
  browser profiles and schema 5 for scan history and reports.
- **v0.18** — consistent history and reports, keyboard controls and
  verified release archives.
- **v0.19** — saved evidence, cancellation, cache coordination,
  registry validation and case-level quality comparisons.
