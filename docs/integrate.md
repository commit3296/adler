# Integrate Adler

Start with a catalog preview. You can check that your client works without
a username, account, model, provider key or external site requests.

| I want to… | Start here | What to read |
| --- | --- | --- |
| Run a script | [CLI JSON](#cli-json) | Exit status, then stdout |
| Connect an application | [HTTP](#http) | HTTP status and JSON |
| Embed the library | [Rust](#rust) | Typed coverage and execution counts |
| Connect an MCP client | [MCP](#mcp) | Tool discovery, then structured content |

**Before you start** · Use the v0.24 development checkout from its root.
The examples below use a POSIX shell. Python clients need Python 3.11+
and only the standard library. For CLI, HTTP and MCP, build the Web assets
with `npm ci && npm run build` in `adler-server/web`, then run
`cargo build --locked -p adler-cli` at the root. Rust alone only needs
`cargo build --locked -p adler-core --example coverage --example read_report`.
Setup can download dependencies. All examples run offline afterwards.

**Check your result** · Look for `schema_version` 2, `catalog` set to
`base` and `state` set to `partial`. Of 1,821 listed entries, policy
blocks 636. The remaining 1,185 are an upper bound before input checks.
HTTP and MCP include these fields under `base` in the example output.

## CLI JSON

Run the first line to see the raw result. The second checks the response
in Python. Parse stdout only after exit 0. Invalid options exit 2.
An empty preview succeeds. Exit 1 on a scan means no found row and can
include uncertain results.

```sh
target/debug/adler --no-wmn --coverage --format json
ADLER_BIN=target/debug/adler python3 -B examples/integration/cli.py
```

## HTTP

The example starts a private loopback server, waits for health, sends
`POST /api/coverage` with `{}` and shuts it down. It checks six selections
and three bad requests. Handle HTTP 400 by reading `error`.
For scan progress, open `GET /api/scan/:id/stream` separately.

```sh
python3 -B examples/integration/http_preview.py target/debug/adler --include-base
```

## Rust

Use `CoveragePreview::for_filter` on the startup catalog before filtering.
The first program prints coverage. The second reads a fictional private
report and rejects unsupported versions and inconsistent counts.

```sh
target/debug/examples/coverage
target/debug/examples/read_report < examples/integration/incomplete.json
```

## MCP

The client initializes stdio and Streamable HTTP sessions, discovers
`catalog_coverage` via `tools/list` and compares structured results with
the JSON text fallback. Handle JSON-RPC `error.code` first. For a tool
failure check `result.isError` and `result.structuredContent.error`.

```sh
python3 -B examples/integration/mcp.py target/debug/adler
```

## Recognize a partial result

```sh
python3 -B examples/integration/cli.py --report examples/integration/incomplete.json
```

In the shared fixture three sites were selected. One returned a negative,
one was uncertain and one never returned. Check for `incomplete` and one
unreturned site. Missing execution metadata means the scope is unknown.
A missing row cannot establish a negative.

## Read older data

| Payload | Version | Reader rule |
| --- | --- | --- |
| Selected coverage | 1 | Read counts only. Rank exclusions cannot be recovered. |
| Catalog preview | 2 | Read state, rank partition and nullable top. |
| Native saved scan | 5 | Keep the original bytes and preserve older imports. |
| Private report | 6 | Check execution separately from returned rows. |
| Public redaction | Unversioned | Only redacted, replayable, total, found, not_found and uncertain. No replay. |

Check the payload version independently of the Adler package version.
Accept additive fields on supported private formats. Reject an unknown
schema before interpreting counts.

## Upgrade from v0.23.0

Replace `{"filter":{"top":50}}` with `{"top":50}` in the HTTP body or
MCP tool arguments. Previously the nested field could silently select
the full catalog. Now it returns `invalid_filter`. The flat request lists
32 base entries. MCP uses `include_nsfw` where HTTP uses `nsfw`.

Back up history before upgrading. Test on a copy. Conflicting timestamps
are skipped and legacy imports may take more disk space. If you roll back,
stop the new writer and restore the untouched backup with v0.23.0.

## Why do I see 2,205 entries?

CLI and Web normally combine two catalogs. Start either with `--no-wmn`
to match MCP and the default embedded Rust registry. Check startup flags,
custom catalogs and rank filters before comparing counts. A rank cutoff
drops entries with no rank.
