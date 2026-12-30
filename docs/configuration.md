# Configuration

[한국어](configuration.ko.md) | **English** · [README](../README.md)

## Registering the server

**Claude Code**: register it with one command.

```sh
claude mcp add ncloud --scope user -- uvx ncloud-mcp-server@0.9.4
```

`--scope` picks where it is registered.
- `local` (default): only you, only in the current project (stored in `~/.claude.json`)
- `user`: only you, in every project
- `project`: stored in `.mcp.json` at the project root and shared with your team

Check with `claude mcp list`; remove with `claude mcp remove ncloud`.

**Other MCP clients**: add it to the config file directly.

```jsonc
// .mcp.json
{
  "mcpServers": {
    "ncloud": {
      "command": "uvx",
      "args": ["ncloud-mcp-server@0.9.4"]
    }
  }
}
```

Pinning a version (`@0.9.4`) is recommended. The package is published on [PyPI](https://pypi.org/project/ncloud-mcp-server/).

## Settings

All settings are environment variables of the server process.

| Variable | Default | Description |
|---|---|---|
| `NCP_ALLOW_WRITE` | off | `true` (or `1`, `yes`) registers `ncp_write` |
| `NCP_WRITE_ALLOWLIST` | empty | Comma-separated write entries, `[METHOD ]service:action` (see [Safety](safety.md)). No wildcards |
| `NCP_MCP_EXTRA_SERVICES` | empty | Comma-separated `zone:service` entries for shared-gateway services that are not listed (see [Services that are not listed](services.md#services-that-are-not-listed)). Zone and service are read without case and spaces. No wildcards |
| `NCP_MCP_CONFIG` | `~/.ncloud/configure` | Credentials file |
| `NCLOUD_ACCESS_KEY`, `NCLOUD_SECRET_KEY`, `NCLOUD_ZONE` | unset | Add the profile `env-<zone>` |
| `NCP_MCP_AUDIT_LOG` | off | File to append one JSON line per `ncp_write` call (see [Write audit log](#write-audit-log)) |
| `NCP_MCP_TIMEOUT` | `30` | Seconds per request (5-120) |
| `NCP_MCP_RETRIES` | `2` | Extra attempts for reads on 429, 5xx, timeouts and network errors (0-5). Writes are never retried |
| `NCP_MCP_CONCURRENCY` | `5` | Requests in flight per server process, automatic paging included (1-20) |
| `NCP_MCP_MAX_RESULT_CHARS` | `100000` | Upper bound on one result, in characters of JSON (10,000-2,000,000) |

Entries of `NCP_WRITE_ALLOWLIST` and `NCP_MCP_EXTRA_SERVICES` that cannot be read are not dropped silently:
`ncp_profiles` lists them under `config_warnings`.

Claude Code: give each variable as `-e NAME=value` after the server name and before `--`.

```sh
claude mcp add ncloud --scope user \
  -e NCP_ALLOW_WRITE=true \
  -e NCP_WRITE_ALLOWLIST="vserver:stopServerInstances,vserver:startServerInstances" \
  -e NCP_MCP_AUDIT_LOG="$HOME/ncloud-mcp-audit.jsonl" \
  -- uvx ncloud-mcp-server@0.9.4
```

Other clients: add an `"env"` object to the server entry.

```jsonc
// .mcp.json
{
  "mcpServers": {
    "ncloud": {
      "command": "uvx",
      "args": ["ncloud-mcp-server@0.9.4"],
      "env": {
        "NCP_ALLOW_WRITE": "true",
        "NCP_WRITE_ALLOWLIST": "vserver:stopServerInstances,POST subaccount:/sub-accounts",
        "NCP_MCP_AUDIT_LOG": "/var/log/ncloud-mcp/audit.jsonl"
      }
    }
  }
}
```

Restart the MCP server after changing a variable.

## Write audit log

With `NCP_MCP_AUDIT_LOG=<file>`, every `ncp_write` call appends one JSON line to the file (it is off by default):

```json
{"time": "2026-12-06T01:02:03.456Z", "profile": "mycompany-pub", "zone": "pub", "method": "GET",
 "target": "ncloud.apigw.ntruss.com/vserver/v2/stopServerInstances",
 "param_keys": ["regionCode", "serverInstanceNoList"], "body_keys": [],
 "status": 200, "request_id": "8b1f...", "result": "ok"}
```

- **Only the names of parameters and body fields are written, never their values**: a body can hold a
  password or an init script. `request_id` is NCP's `requestId` when the response has one.
- `result` is `ok` (status below 400), `error` (status 400 or above, or a network error before the
  request was sent), `unknown` (NCP may have applied it; check the resource: a timeout or a connection
  that broke after sending, HTTP 502 or 504 from the gateway, an internal error, or the call cancelled
  in flight) or `rejected` (refused before sending, e.g. not in `NCP_WRITE_ALLOWLIST`).
  Rejected calls are logged so the log shows everything the agent tried to change.
- `target` is `host/path` once the request is built; a rejected call has the `service:action` that was
  asked for (`vserver:stopServerInstances`).
- A write answered with HTTP 502 or 504 carries `warning` in its result: it may have been applied.
- If the line cannot be written, the write's result is unchanged and carries `audit_warning`.
- Reads (`ncp_read`) are not logged. Credential reads allowed through `ncp_write` are.
