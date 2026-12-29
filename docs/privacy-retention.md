# Privacy and retention

Adler can run without durable history, but some surfaces persist local
artifacts so operators can compare scans, build timelines, and let MCP
clients inspect previous work.

## Local controls in the v0.20.0 release

- `adler --inventory` reports locations, file counts, sizes, eligible
  candidates and skipped or unreadable files. Paths can contain personal
  information. An error can leave partial counts.
- `adler --cleanup-preview history` limits inspection to one scope. Other
  choices are `cache` and `watch`. Both inventory and preview are read-only.
- `adler --web --ephemeral` ignores saved history and keeps new scans in
  memory. One-shot and batch scans also accept `--ephemeral`. This disables
  the result cache and browser backends. Watch, audit logs, doctor and MCP
  cannot run in this mode. Existing files remain on disk. Network requests,
  shell history, external logs, browser preferences and explicit exports
  remain outside this protection.
- [Private replay manifests](v0.20.0-beta.md) and exports live wherever
  you save them. Manage them separately. The Web redaction checkbox applies
  only to report downloads. Row exports contain identifiers.

## What is stored

- CLI result cache: ordinary one-shot scans may read/write a cache file
  unless `--no-cache` is used. Clear it with `adler --cache-clear` or
  override its location with `--cache-path`. Coordination files ending
  in `.lock` and `.generation` may remain after clearing. They contain
  no scan results. Leave them in place while writers may be active.
- Web scan history: unless you specify `--scans-dir`, `adler --web` writes finished scan JSON files under
  `$XDG_CACHE_HOME/adler/scans/`, falling back to
  `$HOME/.cache/adler/scans/`.
- Watch snapshots: `adler --watch` keeps the last confirmed matches in
  `watch/<username>.json` beside the result cache. An uncertain result
  or a smaller scope can retain an older match indefinitely. An explicit
  negative removes it. Delete the snapshot to reset the baseline.
  Clearing the result cache leaves watch snapshots intact.
- MCP history resources: MCP does not write scan history by itself, but
  it reads the same persisted web scan directory for
  `get_scan_history`, `diff_scans`, `adler://scans/{id}`,
  `adler://scans/{from}/diff/{to}`, and
  `adler://timelines/{username}`.
- Investigation reports: `adler --report-scan <ID>` reads a persisted
  scan and writes a Markdown, JSON or HTML report to stdout. If you redirect
  it to a file, that file contains the same case material in a more
  portable form.

Persisted scan files include the scanned username, request scope,
summary counts, per-site outcomes, URLs, evidence strings, normalized
profile evidence, confidence scores and reasons, identity cluster
candidates, elapsed timings, and disabled-site context when the scan was
launched through the Web API. Timelines, diffs, watch output, and
investigation reports are derived from these artifacts.

Avatar perceptual hashing is opt-in for CLI scans via `--avatar-hash`.
When enabled, Adler fetches avatar URLs already found by enrichment,
applies response size, content-type, timeout, and redirect limits, and
uses the scan's global `--proxy` or `--tor` setting for those image
requests. It stores only a normalized hash such as `dhash64_v1:...`.
Raw image bytes are not persisted in scan JSON, reports, MCP output, or
Web output. Avatar hashes are weak/supporting identity evidence: an
avatar-hash-only match is not treated as a confident hard merge.

Evidence access metadata is deliberately coarse. It can record the
transport tier, whether Adler escalated to a heavier route, whether an
authenticated access path was used, and when evidence was observed. It
does not store session names, cookie values, header values, proxy URLs,
or egress names. Persisted Web request context may still record the
operator-selected egress names for a scan so later reports can explain
scope.

## Cache and rule identity in v0.21.0 development builds

New bundled outcomes include a `provenance` object with the ledger's
`site_id` and `rule_revision`. An edited or custom rule cannot acquire
these fields by matching a display name. Older results remain unattributed.
The observation ID identifies one check. A cache hit retains this ID and
sets its origin to `reused`. Saving a scan has its own revision.

Version 2 caches contain usernames, URLs, conclusions and supporting
evidence in plain JSON. Protect the file like a saved scan. Its SHA-256
digest checks compatibility with the resolved site, inherited settings,
username, observation, build version and scoring model. It offers no
protection against a writer who can replace the file. Keep credentials
out of URL templates and evidence.

One-shot and batch scans check current eligibility before reuse. The
shared CLI cache skips enrichment, correlation, avatar hashing, explicit
sessions, proxy routing, browser backends, User-Agent rotation and
robots-aware runs. Rules requiring sessions, request headers or bodies,
hard egress restrictions or URL credentials bypass it individually.
Use `--no-cache` to bypass both reading and writing.

Version 1 entries lack the required context. Inventory can still identify
those files. Loading one yields no hits and preserves its bytes until the
first fresh cache write replaces it. Unsupported future versions are
preserved. Expiry limits reuse. For immediate deletion use
`adler --cache-clear` with the same cache path.

## Retention

On save, Web keeps the newest 200 eligible scans. Automatic pruning and
cleanup previews exclude undated records, incomplete or interrupted scopes,
mismatched summaries, conflicting rows and unreadable or unsupported files.
A known Unix epoch is a valid date. An explicit `undated: true` with a zero
placeholder stays outside chronology and pruning.

Protected files do not count toward the limit, so disk usage can grow.
After stopping writers, back up the directory and move preserved imports
to a separate private archive. To recover an import, restore a verified
original into a fresh `--scans-dir` and inspect it there. Keep unknown
dates and missing results intact. Use a temporary
`XDG_CACHE_HOME` for short-lived investigations. Markdown, JSON and HTML
reports are not pruned by Adler because they are ordinary files wherever
the operator redirects stdout.

Starting with v0.18.0, Web and MCP also honor `--scans-dir`. Each process
uses its own configuration. To isolate a session, choose an empty directory
and pass the same path only to clients that should share this history.
The option does not redirect the result cache or watch snapshots.
On v0.17.0, set a temporary cache root for each process instead.

```bash
(
  session_cache="$(mktemp -d)" || exit 1
  printf 'Session cache saved in %s\n' "$session_cache"
  XDG_CACHE_HOME="$session_cache" adler --web
)
```

After shutdown, review the printed directory before removing it. The
parent shell's cache setting still points to its original location.

## Exposure boundaries

By default, Web and MCP HTTP servers bind to loopback. Binding either
surface to `0.0.0.0` exposes scan APIs, history, diffs, timelines, and
resource metadata to the network without Adler-provided authentication.
Only do this behind your own access control on a trusted network.

Scan ids are not passwords, but they are capability-like local tokens:
any client that can reach the Web API or MCP resource surface and knows a
scan id can read that scan artifact. Do not share scan ids or report
files outside the authorization boundary for the investigation.

MCP over stdio is local to the launched process, but the client receives
the same history resources the server can read from disk.

## Responsible use

Adler aggregates public profile URLs and evidence, and aggregation can
make sensitive patterns easier to see. Use it only for your own accounts,
authorized security testing, bug-bounty work, defensive research, or
investigations with a lawful basis. Do not use persisted artifacts,
timelines, reports, or clusters to harass, dox, stalk, or surveil people
without authorization.

## Operator checklist

- Use `--no-cache` for one-shot scans that should not touch the result
  cache.
- Use `--avatar-hash` only when external avatar fetching is authorized
  for the investigation; leave it off for ordinary scans.
- Use a temporary `XDG_CACHE_HOME` for throwaway Web or MCP sessions.
- Delete `$XDG_CACHE_HOME/adler/scans/` or override it with
  `--scans-dir` when a case needs separate retention.
- Treat redirected Markdown/JSON reports as case files and delete or
  move them with the same retention policy as the underlying scan
  artifacts.
- Keep non-loopback `--web-bind` and `--mcp-http` deployments behind
  authentication and transport security that you control.
- Keep scan ids inside the same trust boundary as the scan files.
- Avoid storing scan artifacts longer than the authorization or
  investigation need requires.
