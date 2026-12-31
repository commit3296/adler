<p align="center">
  <img src="assets/readme-web-ui.webp" alt="Adler Web UI running a scan with confidence chips and transport telemetry" />
</p>

<p align="center">
  <a href="https://github.com/commit3296/adler/actions/workflows/ci.yml"><img src="https://github.com/commit3296/adler/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://crates.io/crates/adler-cli"><img src="https://img.shields.io/crates/v/adler-cli.svg" alt="crates.io"></a>
  <a href="https://docs.rs/adler-core"><img src="https://docs.rs/adler-core/badge.svg" alt="docs.rs"></a>
  <a href="https://adler-docs.pages.dev/"><img src="https://img.shields.io/badge/docs-adler--docs.pages.dev-orange?logo=cloudflarepages&logoColor=white" alt="Docs"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT"></a>
</p>

<p align="center">
  <a href="https://github.com/commit3296/adler/actions/workflows/audit.yml"><img src="https://github.com/commit3296/adler/actions/workflows/audit.yml/badge.svg" alt="cargo-audit"></a>
  <a href="https://github.com/commit3296/adler/actions/workflows/codeql.yml"><img src="https://github.com/commit3296/adler/actions/workflows/codeql.yml/badge.svg" alt="CodeQL"></a>
  <a href="https://scorecard.dev/viewer/?uri=github.com/commit3296/adler"><img src="https://api.scorecard.dev/projects/github.com/commit3296/adler/badge" alt="OpenSSF Scorecard"></a>
  <a href="https://www.bestpractices.dev/projects/13082"><img src="https://www.bestpractices.dev/projects/13082/badge" alt="OpenSSF Best Practices"></a>
</p>

# Adler

Adler is an open-source username search tool written in Rust. Review your
public profiles in the CLI or web UI, inspect evidence behind uncertain
results and export reports. Integrations include a Rust library, an HTTP
API and a Model Context Protocol (MCP) server.

Adler v0.23.0 lists 2,205 [registry entries](#site-registry) by default.
Policy checks block 645 of these entries before dispatch. Availability varies by site. A matching username alone
cannot establish who owns a profile.

## Documentation

[Install](https://adler-docs.pages.dev/install/) ·
[Quickstart](https://adler-docs.pages.dev/quickstart/) ·
[User manual](https://adler-docs.pages.dev/) ·
[Rust API](https://docs.rs/adler-core) ·
[Roadmap](PLAN.md)

## [Integrate Adler](docs/integrate.md)

Try an offline preview with [CLI JSON](docs/integrate.md#cli-json),
[HTTP](docs/integrate.md#http), [Rust](docs/integrate.md#rust) or
[MCP](docs/integrate.md#mcp). Each route uses the same base catalog and
explains how to recognize an incomplete report.

## How Adler compares

[Compare Adler, Sherlock and Maigret](https://adler-docs.pages.dev/compare/)
by interface, integration, retention and export format. The individual
guides cover [Sherlock and spreadsheet workflows](https://adler-docs.pages.dev/alternatives/sherlock/)
and [Maigret and visual reports](https://adler-docs.pages.dev/alternatives/maigret/).

## Check coverage without a scan

Run `adler --coverage` for English,
`adler --coverage ru` for Russian or `adler --coverage --format json`
for aggregate counts. Web offers **Preview coverage** in advanced
filters. MCP exposes `catalog_coverage`. No username is needed.

[Coverage schema 2](docs/v0.23.0-stage07.md) distinguishes empty filters,
rank exclusions and static blocks. A rank cutoff can exclude unranked
sites even if the cutoff exceeds the number of matches. Saved reports
use the original selection. See [replay compatibility](docs/v0.23.0-stage03.md).
The [v0.23 attribution review](docs/v0.23.0-stage06.md) identifies
25 more base entries by ID and rule revision. These attributions affect
the unknown source count only. They do not add searchable tags or
establish when a rule was last validated.

## Evidence, confidence, and reports

Recent Adler builds carry more than a Found/NotFound verdict. JSON,
Web/API, MCP, and investigation-report surfaces can expose the detection
evidence behind a result, normalized profile evidence such as display
names or external links, confidence scores with machine-readable
reasons, and deterministic identity-cluster candidates when multiple
found profiles share strong structured evidence.

In [v0.21.0](https://adler-docs.pages.dev/upgrade-021/), scores are
heuristic points for a site verdict. Verification remains unknown even
at the highest score. Reused results, repeated observations and transport
changes grant no additional points. A finished scan can be unsaved.
See the [report guide](docs/v0.20.0-beta.md) for private replay,
redacted reports and English or Russian overviews.
Check the [storage status](docs/v0.20.0-storage.md) before closing the server.

`adler --avatar-hash` is an opt-in enrichment step for cases where
external avatar fetching is appropriate. It hashes extracted avatar
images with bounded size/type/timeout checks and stores only the
normalized hash; raw image bytes are not persisted. Avatar hashes are
supporting evidence for clustering, not standalone identity proof.

Use `adler --report-scan <SCAN_ID>` for a Markdown investigation report,
`adler --report-scan <SCAN_ID> --report-format json` when another tool
should consume the report model directly, or
`adler --report-scan <SCAN_ID> --report-format html > report.html` for a
self-contained local case file. These reports are derived from local scan
artifacts; see [Privacy and retention](docs/privacy-retention.md) for what
gets stored and how to handle scan ids, evidence, clusters, and report files.

## Detection rate

After merging the registries, 2,246 entries remain enabled.
The default filter lists 2,205 of them, down from 2,213 in v0.18.0.
[Eight additional restrictions](docs/v0.19.0-registry.md#stage-5-decisions-unreleased)
account for the change. These counts describe
the registry configuration. They cannot tell you how many sites will return
a conclusive result or how often the result will be correct.

The [offline quality checks](bench/registry-quality/) compare metadata
completeness and synthetic verdicts across releases. The
[quality report](https://adler-docs.pages.dev/quality/) explains the results.
The [independent panel](docs/v0.23.0-stage09.md) has no contributions yet.
Real-world precision and recall remain unknown.
The [v0.23.0 quality preview](docs/v0.23.0-stage11.md) separates
metadata changes, fictional checks and independent evidence.

The [registry health checks](https://github.com/commit3296/adler/blob/v0.19.0/docs/registry-health-baselines.md)
use sample accounts. To interpret a test, check the date, sample size and
number of uncertain outcomes before drawing conclusions about coverage.

## Crates

| Crate         | Kind | Purpose                                              |
| ------------- | ---- | ---------------------------------------------------- |
| `adler-core`  | lib  | Detection engine, site registry, executor.          |
| `adler-server`| lib  | HTTP API + SSE streaming + scan persistence; embeds the SolidJS web UI via `rust-embed`. |
| `adler-mcp`   | lib  | Model Context Protocol server (`rmcp`); exposes the OSINT surface to AI agents over stdio + Streamable HTTP+SSE. |
| `adler-cli`   | bin  | `adler` command-line interface; `--web` launches the embedded server + UI in-process; `--mcp` / `--mcp-http` launch the MCP server. |

## Install

From crates.io (compiles locally, ~1–2 min):

```bash
cargo install adler-cli
```

Pre-built binary from the GitHub release (instant, no compile):

```bash
cargo binstall adler-cli            # https://github.com/cargo-bins/cargo-binstall
```

From source:

```bash
git clone https://github.com/commit3296/adler.git
cd adler
# Use Node.js 24 to build the embedded Web UI.
(cd adler-server/web && npm ci && npm run build)
cargo install --locked --path adler-cli
```

Requires Rust ≥ 1.88. The installed binary is `adler`. The library
([`adler-core`](https://crates.io/crates/adler-core)) is published separately
for embedding the engine in your own tools — see the
[*Library*](#library) section below.

### Verify release artifacts

Every platform archive attached to a GitHub Release is signed with
[Sigstore cosign](https://github.com/sigstore/cosign) using the GitHub
Actions OIDC identity — no long-lived keys are kept, the signing
certificate is short-lived and bound to the exact workflow that
produced it (visible in the [Rekor](https://search.sigstore.dev/)
transparency log). The signature (`.sig`) and certificate (`.pem`) are
uploaded alongside each archive on the release page.

```bash
TAG=v0.23.0                                  # or whichever release
ARCHIVE=adler-x86_64-unknown-linux-gnu.tar.gz

# Pull the archive + its signature + certificate from the release.
gh release download "$TAG" --repo commit3296/adler \
  --pattern "$ARCHIVE" --pattern "$ARCHIVE.sig" --pattern "$ARCHIVE.pem"

# Verify the signature is bound to this repo's release.yml workflow.
cosign verify-blob \
  --certificate "$ARCHIVE.pem" \
  --signature   "$ARCHIVE.sig" \
  --certificate-identity "https://github.com/commit3296/adler/.github/workflows/release.yml@refs/tags/$TAG" \
  --certificate-oidc-issuer 'https://token.actions.githubusercontent.com' \
  "$ARCHIVE"
```

A successful verification prints `Verified OK`. The certificate identity
must match the Adler release workflow and the exact tag selected above.
Use a separate download directory for each tag to keep archives and their
signatures together.

## Security posture

Adler keeps the public repository on a PR-only hardening path: CI,
CodeQL, cargo-audit, OpenSSF Scorecard, Dependabot security updates,
secret scanning with push protection, and cargo-fuzz seed targets all
run from GitHub. The release workflow signs artifacts with Sigstore
OIDC, and security-sensitive automation is owned through
`.github/CODEOWNERS`.

Workflow actions and Docker base images are pinned to commit/digest
inputs. Update those pins through dependency PRs or by following
[Security operations](docs/security-operations.md); do not switch them
back to floating tags in drive-by maintenance.

## Build & run

```bash
(cd adler-server/web && npm ci && npm run build)
cargo build --locked --workspace
cargo run -p adler-cli -- alice
```

Logging is controlled by the `ADLER_LOG` env var (defaults to `adler=info`):

```bash
ADLER_LOG=adler=debug cargo run -p adler-cli -- alice
```

## Usage

`adler <username>` scans the embedded registry; everything else is a
knob. Text output shows Found and Uncertain by default and hides
NotFound — pass `--all` for the full list. Results stream into a
terminal as they resolve; piped output is collected and ordered. Exit
codes: `0` found, `1` nothing found, `2` error.

A few of the most common knobs:

```bash
adler --tag dev,social alice               # filter by tags
adler --top 50 alice                       # popularity rank <= 50
adler --format ndjson alice                # one JSON object per line
adler --proxy socks5://host:1080 alice     # single proxy for everything
adler --browser-backend local alice        # bot-protected sites via Chrome
adler --input users.txt                    # batch many usernames
adler --watch alice                        # diff vs last run
```

→ Complete flag reference, grouped by intent (filtering / output /
network & sessions / browser & cache / batch & enrichment), is on the
[**Usage**](https://adler-docs.pages.dev/usage/) page.
`adler --help` lists every flag with its short doc; the docs page adds
the bigger picture.

### Filter contract

All scan surfaces use the same registry filter semantics. The names
differ slightly because CLI flags are kebab-case, HTTP JSON is
snake_case, and MCP exposes agent-friendly JSON arguments:

| Meaning | CLI | Web / HTTP API | MCP |
| --- | --- | --- | --- |
| Include site names containing any term, case-insensitive | `--only NAME` | `only: string[]` | `only: string[]` |
| Exclude site names containing any term, case-insensitive | `--exclude NAME` | `exclude: string[]` | `exclude: string[]` |
| Include sites carrying any tag, case-insensitive exact match | `--tag TAG` | `tag: string[]` | `tag: string[]` |
| Exclude sites carrying any tag | `--exclude-tag TAG` | `exclude_tag: string[]` | `exclude_tag: string[]` |
| Include adult-content sites | `--nsfw` | `nsfw: boolean` | `include_nsfw: boolean` |
| Keep ranked sites with `popularity <= N`; drop unranked sites | `--top N` | `top: number` | `top: number` |
| Restrict a web/server scan to named egresses from `--proxy-pool` | n/a | `egress_names: string[]` | n/a |

The v0.23.0 default catalog has 40 ranked entries from a curated seed
dated 2026-05-27. A rank cutoff is an upper bound. Thresholds of 50, 100
and 500 each select the same 40 entries before other filters apply.

Empty arrays / omitted values mean "no filter" for that dimension.
Disabled sites are never scanned. `nsfw` sites are hidden by default,
but asking for `--tag nsfw` / `tag: ["nsfw"]` is also an explicit
opt-in. Multiple include dimensions compose with AND; within a single
dimension, terms compose with OR.

## Web UI

`adler --web` boots a small in-process HTTP server and serves a SolidJS
SPA from the same binary — live SSE-streamed scans, persisted history,
side-by-side diff against an earlier run with a picker for *which*
historical scan to diff against, a read-only access-engine panel,
per-scan egress subset selection when a `--proxy-pool` is loaded, and
a single/batch tab pair so you can paste a list of usernames into the
hero and watch them queue through one at a time. The server persistence
layer also builds timeline events for first-seen, disappeared,
reappeared, and evidence-changed profiles through
`/api/scans/timeline/{username}` and MCP `adler://timelines/{username}`.
A disappearance requires an explicit negative. A gap in coverage does
not imply account deletion. Saved reports stop at the selected scan.

```bash
adler --web                          # http://127.0.0.1:8080
adler --web --web-bind 0.0.0.0:9000  # listen on all interfaces, custom port
```

> **Warning** — the default bind is loopback. Switching to `0.0.0.0`
> exposes the JSON API to your network. Adler is not built to face the
> open internet; put auth in front of any non-loopback bind.

→ The
[**Web UI**](https://adler-docs.pages.dev/web-ui/) page
covers the full feature set, the `/api/*` surface, and the deployment
notes (the SPA is `rust-embed`'d into the binary; rebuild from source
with `npm ci && npm run build` in `adler-server/web/`).

## MCP server

Adler exposes its OSINT surface to AI assistants over the
[Model Context Protocol](https://modelcontextprotocol.io/). Eight
**tools** the agent can call (`catalog_coverage`, `list_sites`, `scan_username` with
streamed progress, `scan_batch`, `doctor_check`, `get_scan_history`,
`diff_scans`, `get_investigation_report`),
nine **resources** it can browse (`adler://registry/{sites,tags,
disabled}`, `adler://scans/recent`, `adler://watchlists/default`,
`adler://scans/{id}` / `adler://scans/{from}/diff/{to}` /
`adler://timelines/{username}` / `adler://reports/{id}` templates),
and three **prompts** with templated OSINT workflows
(`investigate_username`, `audit_registry_health`,
`correlate_accounts`). Two transports — pick whichever fits how the
agent runs.

```bash
adler --mcp                              # stdio: Claude Desktop / Cursor / local agents
adler --mcp-http 127.0.0.1:8766          # HTTP+SSE: remote agents, mounted at /mcp
```

Both CLI-launched MCP transports use the embedded base registry without
the WhatsMyName supplement. Startup overrides (`--sites`, `--only`,
`--exclude`, `--tag`, `--exclude-tag`, `--nsfw`, `--top`) are rejected
before startup. `--no-wmn` explicitly selects the existing default.
Registry resources and single-site health checks follow default visibility.
Tool-level filters operate within the server registry.

The HTTP transport inherits `rmcp`'s loopback `allowed_hosts`
DNS-rebind guard out of the box; non-loopback binds expose the API
without authentication, so only do it on a trusted network. The
`top` filter on MCP scan tools is a popularity-rank ceiling
(`popularity <= top`), not "return at most N results"; unranked sites
are excluded when it is set. The
`instructions` block sent on `initialize` restates the project's
ethical bound (authorised security testing / OSINT research /
defensive work only; no harassment, doxxing, or unauthorised
surveillance) so the agent's first peek at the server names what's
in scope.

→ The [**Usage**](https://adler-docs.pages.dev/usage/#mcp-server)
page lists every tool / resource / prompt with its arguments and
return shape. Try the [offline MCP client](docs/v0.24.0-stage06.md)
over stdio and Streamable HTTP. The [full probes](adler-mcp/examples/README.md)
use temporary history and skip external diagnostics by default.

## Privacy and retention

Adler stores local artifacts only for surfaces that need reuse:
one-shot scans may use the result cache, `--watch` retains confirmed
matches across gaps, and `adler --web` writes finished scan JSON
under `$XDG_CACHE_HOME/adler/scans/` (falling back to
`$HOME/.cache/adler/scans/`). MCP history, diff, timeline, and report
surfaces read that same web history directory but do not create scan
history by themselves.

Use `--no-cache` for one-shot scans that should not touch the result
cache, `adler --cache-clear` to remove the cache file, a temporary
`XDG_CACHE_HOME` for temporary Web/MCP sessions, and `--scans-dir` to
select a report directory. Since v0.18.0, Web and MCP honor this setting.
Set it separately on each process.
Non-loopback `--web-bind` and
`--mcp-http` expose history and scan APIs without Adler-provided
authentication; put your own access control in front of them.

→ Details live in [docs/privacy-retention.md](docs/privacy-retention.md).

## Access engine

Adler supports several optional transports. Availability depends on
local configuration and site policies.

- **Browser backend** (`--browser-backend local` / `browserbase` /
  `flaresolverr`) — operator-provided browser execution for sites tagged
  `bot-protected` (Ko-Fi, CodePen, DeviantArt, and similar surfaces today).
  Bounded by `--browser-budget` so a misconfigured flag can't burn a quota.
  Challenge shells still classify as `Uncertain(reason)` unless the rendered
  page exposes strict profile evidence.
- **TLS-fingerprint impersonation** (`cargo install --features
  impersonate`) — in-process Chrome 134 BoringSSL handshake for sites
  tagged `protection: tls-fingerprint`. Much cheaper than a real
  browser.
- **Egress pool** (`--proxy-pool <file>`) — per-site geo / IP-type
  routing. Sites with an `access` policy pick a matching proxy; sites
  without stay on the default egress. Region tags can supply a soft
  preference since v0.12. The [v0.23.0 metadata review](docs/v0.23.0-stage05.md)
  counts these labels on 778 of 2,575 raw entries and 723 of 2,205 default
  entries. These counts measure metadata coverage only.
- **Sessions** (`--sessions <file>`) — operator-supplied cookies /
  tokens for login-walled sites. Per-site `[name]` tables; values
  redacted from logs. Reddit is session-gated: either provide
  `[reddit] Authorization = "Bearer <token>"` manually, or set
  `REDDIT_CLIENT_ID` / `REDDIT_CLIENT_SECRET` and Adler will fetch an
  app-only OAuth bearer token for the `reddit` session. Without one of
  those opt-in credentials Adler reports `session_required` instead of
  probing anonymously.
- **Automatic escalation** (`--escalation-budget N` / `--no-escalation`)
  — when the cheap path returns `Uncertain(cloudflare_challenge |
  rate_limited)`, the router automatically retries through the browser
  backend. Bounded by its own budget. Outcomes carry `transport` and
  `escalations` telemetry so it's clear which path produced each
  verdict. `adler --doctor --suggest-protection` (since v0.13) reads
  that telemetry across runs and flags sites that consistently
  escalate as candidates for adding `protection: cloudflare` up front.
- **Browser matrix diagnostics** (`adler --doctor --browser-matrix`) —
  compares protected sites' primary `known_present` user through the
  configured access path and a raw/no-browser baseline. Use it to decide
  whether `local`, `browserbase`, `flaresolverr`, egress, or a session is
  actually improving detection.

→ Full guide with the TOML formats, guardrails, and trade-offs lives at
[**Access engine**](https://adler-docs.pages.dev/access-engine/).

## Library

`adler-core` is the runtime-agnostic engine that powers the CLI,
published separately on [crates.io](https://crates.io/crates/adler-core)
for embedding in your own Rust tools — a Discord bot that checks
usernames, a security tool that flags exposed identities across a
watchlist, a CI gate that asserts a name isn't claimed elsewhere.
The core crate also exposes `WatchlistConfig` for modelling watched
usernames, aliases, and site/tag scopes without coupling that model to
CLI loops, web state, or a scheduler. Add `ScanSchedule` when a caller
needs a repeated-scan policy while keeping timers and task queues in its
own runtime.

```toml
[dependencies]
adler-core = "0.19"
tokio = { version = "1", features = ["macros", "rt-multi-thread"] }
```

→ Minimal worked example, the notable `ClientBuilder` knobs, and the
per-version breaking-change log are on the
[**Embedding**](https://adler-docs.pages.dev/embedding/)
page. The complete API reference is on
[docs.rs/adler-core](https://docs.rs/adler-core).

## Site registry

The base registry (`adler-core/data/sites.json`) contains 1,900 entries
under MIT. The WhatsMyName file contains 675 entries under CC BY-SA 4.0.
The loader skips 264 overlapping entries and excludes 65 disabled entries
from listings. The default filter also hides 41 entries tagged `nsfw`.
Pass `--no-wmn` to use the base registry alone.
Detections are imported
**unverified** — `adler --doctor` validates every signal, `--doctor
--fix` proposes corrected ones, and `--doctor --fix --apply --sites
<path>` (since v0.12) patches them straight into the JSON file with
an atomic sibling-`*.tmp` rewrite.

→ Detailed lineage, schema, signal model, and doctor workflow live in
[**Site registry**](https://adler-docs.pages.dev/site-registry/).

## Troubleshooting

Common questions ("Why is everything Uncertain?", "Why does Adler find
fewer accounts than Sherlock?", "How do I scan Instagram?", …) are
covered in the [**FAQ**](https://adler-docs.pages.dev/faq/) on
the docs site.

For CI / contributor-facing commands (`cargo fmt`, `cargo clippy`,
`cargo test`), see [CONTRIBUTING.md](CONTRIBUTING.md).

## Ethics & responsible use

Adler aggregates publicly reachable profile URLs, but aggregation makes
intrusion easy — please use it responsibly.

**Intended uses:** checking your own accounts; authorized penetration tests
and bug-bounty engagements; security research; and OSINT investigations with
a lawful basis. **Do not** use Adler to stalk, harass, dox, or surveil
people without authorization, or to mass-target individuals.

**Detect, never circumvent.** Adler reports anti-bot responses (rate limits,
Cloudflare challenges, captchas) as `Uncertain` — it does not solve captchas
or bypass access controls. It rate-limits per host, supports `--max-rps` and
`--respect-robots`, and writes an optional `--audit-log` of every request.
See [SECURITY.md](SECURITY.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## License

The Adler **code** is licensed under the [MIT License](LICENSE).
See [NOTICE.md](NOTICE.md) for data sources, authors and modifications.

The default site registry (`adler-core/data/sites.json`) is also under MIT
— it is derived from the Sherlock project (MIT) and the Maigret project
(MIT). See the file's `_comment` header and the corresponding importer
scripts in `scripts/` for attribution.

The supplementary registry (`adler-core/data/sites_wmn.json`, included
by default; opt-out with `adler --no-wmn`) is derived from WhatsMyName
and licensed [CC BY-SA 4.0](LICENSE-CC-BY-SA-4.0). Adler's MIT licence
does not cover this file; downstream redistribution must preserve
attribution and the `ShareAlike` obligation on derivative data.
