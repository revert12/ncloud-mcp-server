# ncloud-mcp-server

[한국어](https://github.com/revert12/ncloud-mcp-server/blob/main/README.ko.md) | **English**

Let your AI assistant look up your NAVER Cloud Platform (Ncloud) resources, and change them only if you allow it.

A few generic, signed tools reach every Ncloud API instead of one tool per API, so connecting the server
costs almost no conversation context. Public (`pub`), government (`gov`) and financial (`fin`) zones are supported.

> This is not an official NAVER Cloud project.

## Quick start

**1. Install [uv](https://docs.astral.sh/uv/)** (Python 3.10 or later).

**2. Put an access key in `~/.ncloud/configure`**, the file the Ncloud CLI uses:

```ini
[mycompany-pub]
ncloud_access_key_id = <access key>
ncloud_secret_access_key = <secret key>
ncloud_zone = pub
```

The profile name must end with its zone (`-pub`, `-gov` or `-fin`). A sub-account key with read-only permissions is
recommended. More profiles, environment variables and the rules: [Credentials](https://github.com/revert12/ncloud-mcp-server/blob/main/docs/credentials.md).

**3. Register the server.** Claude Code:

```sh
claude mcp add ncloud --scope user -- uvx ncloud-mcp-server@0.9.4
```

Other MCP clients (`.mcp.json` or the client's config file):

```json
{
  "mcpServers": {
    "ncloud": { "command": "uvx", "args": ["ncloud-mcp-server@0.9.4"] }
  }
}
```

**4. Ask.** For example:

- "Which NCP account and user does my key belong to?"
- "List my servers in KR with their status and private IP."
- "Which VPCs and subnets do I have in KR?"

Out of the box the server only reads. No tool that can change resources exists until you
[enable writes](#changing-resources).

## Tools

| Tool | What it does |
|---|---|
| `ncp_profiles` | Usable profiles and zones, disabled profiles with the reason, configuration problems. `verify=true` shows who owns each key |
| `ncp_search_docs` | Finds an API action by name or words (English or Korean) in the bundled API guide spec. Offline |
| `ncp_get_doc` | An action's method, parameters and guide page. Offline |
| `ncp_read` | 1 to 50 read-only calls at once, with signing, automatic paging and `fields` to keep only what you need |
| `ncp_write` | Creates, changes or deletes resources. Exists only when writes are enabled |

```jsonc
// Servers, only the fields you need
ncp_read(calls=[{"service": "vserver", "action": "getServerInstanceList", "params": {"regionCode": "KR"},
                 "fields": ["serverName", "serverInstanceStatus.code", "privateIp"]}])

// Not sure which action? Search, then look up its parameters
ncp_search_docs(query="load balancer listener", service="vloadbalancer")
ncp_get_doc(service="vserver", action="getServerInstanceList")
```

More examples and result fields: [Tools](https://github.com/revert12/ncloud-mcp-server/blob/main/docs/tools.md).

## Safe by default

- `ncp_read` runs only actions **proven read-only** by their name (`getServerInstanceList`), not by HTTP method:
  Ncloud's shared gateway accepts even deletes over GET.
- Reads that return secrets (root passwords, `kubeconfig`) are blocked in `ncp_read`.
- Only documented services are called, and signed requests go only to the selected zone's API gateway.
- Writes need two explicit steps: `NCP_ALLOW_WRITE=true`, and each action listed in `NCP_WRITE_ALLOWLIST`.
  Writes are never retried, and an optional audit log records every attempt.
- Keys never appear in results or error messages.

In your MCP client, allow `ncp_read` and ask every time for `ncp_write`
(Claude Code: `mcp__ncloud__ncp_read` in `permissions.allow`, `mcp__ncloud__ncp_write` in `permissions.ask`).
The rules in detail: [Safety](https://github.com/revert12/ncloud-mcp-server/blob/main/docs/safety.md).

## Changing resources

Start the server with `NCP_ALLOW_WRITE=true` and list each action it may call, comma separated.
Shared-gateway actions are written `service:action`; REST-style ones take their method first. There are no wildcards.

```sh
claude mcp add ncloud --scope user \
  -e NCP_ALLOW_WRITE=true \
  -e NCP_WRITE_ALLOWLIST="vserver:stopServerInstances,vserver:startServerInstances" \
  -e NCP_MCP_AUDIT_LOG="$HOME/ncloud-mcp-audit.jsonl" \
  -- uvx ncloud-mcp-server@0.9.4
```

All settings and the audit log format: [Configuration](https://github.com/revert12/ncloud-mcp-server/blob/main/docs/configuration.md).

## More

- [Tools](https://github.com/revert12/ncloud-mcp-server/blob/main/docs/tools.md): examples, results, paging and size limits
- [Safety](https://github.com/revert12/ncloud-mcp-server/blob/main/docs/safety.md): how reads and writes are told apart, the write allowlist
- [Credentials](https://github.com/revert12/ncloud-mcp-server/blob/main/docs/credentials.md): profiles, zones, environment variables
- [Configuration](https://github.com/revert12/ncloud-mcp-server/blob/main/docs/configuration.md): every setting, the write audit log
- [Services](https://github.com/revert12/ncloud-mcp-server/blob/main/docs/services.md): hosts per zone, adding a service, the API guide spec

## Development

```sh
uv sync
uv run pytest
```

See [CONTRIBUTING.md](https://github.com/revert12/ncloud-mcp-server/blob/main/CONTRIBUTING.md).

## License

MIT
