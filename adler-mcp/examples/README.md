# Adler MCP examples

Start with the [offline integration example](../../docs/v0.24.0-stage06.md).
It covers initialization, tool discovery, catalog previews and a fictional
incomplete report over stdio and Streamable HTTP. You only need a built
Adler binary and Python 3.11 or later.

```sh
python3 -B examples/integration/mcp.py target/debug/adler
```

## Full diagnostic probes

Run from the repository root. To build the release binary first, run
`(cd adler-server/web && npm ci && npm run build)` followed by
`cargo build --locked --release -p adler-cli`. Installation may need
network access.

```sh
export ADLER_BIN="$PWD/target/release/adler"
python3 -B adler-mcp/examples/probe_stdio.py
python3 -B adler-mcp/examples/probe_http.py
```

Both scripts use the Python standard library and the adjacent
[probe configuration](probe_config.py). Each starts its own server
with temporary history, home, configuration and cache directories.
Checks include tool discovery, resources and prompts. A failed check
makes the script exit with a nonzero status.

By default `doctor_check` and `scan_username` are skipped. Only the
explicit `--live` flag enables external site requests. Set
`ADLER_MCP_SKIP_LIVE=1` to veto live checks even if the flag is present.

| Script | Transport |
|---|---|
| [probe_stdio.py](probe_stdio.py) | Sends newline-delimited JSON-RPC to `adler --mcp`. |
| [probe_http.py](probe_http.py) | Starts `adler --mcp-http 127.0.0.1:8766` and connects to `/mcp`. Override the port with `ADLER_MCP_PORT`. |

## Client implementation notes

- Match SSE responses by JSON-RPC `id`. Progress notifications may
  arrive before a final response. See `parse_sse_response`.
- Echo the initialization response's `mcp-session-id` header on subsequent
  requests. A stale session returns HTTP 404.
- Handle a JSON-RPC `error` separately from `result.isError`. Invalid
  inputs to `catalog_coverage` have the tool error identifier
  `invalid_filter`. The [integration example](../../examples/integration/mcp.py)
  compares structured values and decoded JSON text.
