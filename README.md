# ncloud-mcp-server

[한국어](https://github.com/revert12/ncloud-mcp-server/blob/main/README.ko.md) | **English**

A lightweight MCP server for NAVER Cloud Platform (Ncloud).

Instead of one tool per API, a **few signed, generic call tools** reach every Ncloud API.
The tool definitions are small, so connecting the server costs almost no conversation context.

> This is not an official NAVER Cloud project.

## Tools

| Tool | Description |
|---|---|
| `ncp_profiles` | Usable profiles and zones, profiles disabled by the rules (with the reason), whether writes are enabled, the credentials file read, and configuration entries that could not be read. With `verify=true`, shows who owns each key (account ID, login alias, main/sub account). Secrets are never returned |
| `ncp_search_docs` | Finds actions by name or words (English or Korean) in the bundled API guide spec. Works offline, no credentials |
| `ncp_get_doc` | Shows an action's HTTP method, parameters (type, required, allowed values, defaults) and guide page, and whether `ncp_read` or `ncp_write` runs it. Works offline, no credentials |
| `ncp_read` | 1 to 50 **read-only** API calls, run 5 at a time. Handles signing, `responseFormatType=json`, list parameter expansion, automatic paging, and `fields` to return only the fields you need. A failed item does not affect the others |
| `ncp_write` | Calls APIs that create, change or delete resources. **Registered only when the server runs with `NCP_ALLOW_WRITE=true`** |

```jsonc
// Not sure which action? Search, look up its parameters, then call it
ncp_search_docs(query="load balancer listener", service="vloadbalancer")
ncp_get_doc(service="vserver", action="getServerInstanceList")

// Server list (only the fields you need)
ncp_read(calls=[{"service": "vserver", "action": "getServerInstanceList", "params": {"regionCode": "KR"},
                 "fields": ["serverName", "serverInstanceStatus.code", "privateIp"]}])

// The same fields as a table: the list becomes {"columns": [...], "rows": [["web-1", "RUN", "10.0.0.5"], ...]}
ncp_read(calls=[{"service": "vserver", "action": "getServerInstanceList",
                 "fields": ["serverName", "serverInstanceStatus.code", "privateIp"], "table": true}])

// Sub accounts (REST-style service)
ncp_read(calls=[{"service": "subaccount", "action": "/sub-accounts"}])

// Several regions at once
ncp_read(calls=[
  {"service": "vserver", "action": "getServerInstanceList", "params": {"regionCode": "KR"}},
  {"service": "vserver", "action": "getServerInstanceList", "params": {"regionCode": "JPN"}}
])
```

## Safety

- **Reads and writes are separate tools.** `ncp_read` accepts only read actions such as
  `get*`, `list*` and `describe*`, plus REST-style GETs. Ncloud's shared API gateway accepts even
  delete actions over GET, so operations are classified by **action name**, not by HTTP method.
- Only actions **proven read-only** are allowed. On shared-gateway services an action counts as a read
  only if it is a single path segment in camelCase starting with a read verb (`getServerInstanceList`).
  Anything else, such as `terminateserverinstances`, `TerminateServerInstances` or
  `terminateServerInstances/x`, is treated as a write and blocked.
- On REST-style services a GET is a write when any path segment starts with a verb that NCP's
  state-changing actions use (`restart`, `stop`, `delete`, ... taken from the API guides and the SDK),
  in any case and with or without `-` and `_`: `restartKafkaService`, `restartkafkaservice`,
  `RESTARTKAFKASERVICE` and `restart-kafka-service` are all blocked. A camelCase segment that does not
  start with a read verb is a write too, so a resource whose name is camelCase (`/repository/myRepo`)
  is refused by `ncp_read`; the error names the segment and how to call it through `ncp_write`.
- **Read actions that return secrets** (`getRootPassword`, `getRootPasswordServerInstanceList`, the NKS
  `kubeconfig`) are blocked in `ncp_read`, also when spelled `kubeconfig.yaml`, `kube-config` or in
  another case. If you really need one, add it to `NCP_WRITE_ALLOWLIST` and call it with `ncp_write`.
- Writes are possible only through `ncp_write`, which appears only when the server runs with
  `NCP_ALLOW_WRITE=true`. Each action must also be listed in `NCP_WRITE_ALLOWLIST` (comma separated).
  Write requests are never retried.
  - For shared-gateway services, write `vserver:stopServerInstances`. The shared gateway takes
    GET and POST as the same call, so both are allowed.
  - For REST-style services, put the method first: `POST subaccount:/sub-accounts`,
    `DELETE subaccount:/sub-accounts/123`. An entry without a method allows GET only,
    and allowing POST on a path does not allow DELETE on it.
  - If you used an entry like `subaccount:/sub-accounts` for POST with 0.5.x or earlier, add the method.
  - **Wildcards are not supported** (`vserver:*` matches nothing): list each action. Entries that cannot be
    read (no `:`, quotes, `;` instead of `,`, an unknown method) are listed under `config_warnings` in
    `ncp_profiles`, verbatim with the reason.
- Callable services are limited to a per-zone allowlist (`src/ncp_mcp/endpoints.py`, based on the official
  NCP API docs). To use a service that is not listed, add it explicitly, e.g. `NCP_MCP_EXTRA_SERVICES="gov:cdn"` (shared-gateway services only; see
  [Services that are not listed](#services-that-are-not-listed)).
- Read requests are retried up to 2 times on 429, 5xx and timeouts (`NCP_MCP_RETRIES`), and concurrent
  requests are limited to 5 (`NCP_MCP_CONCURRENCY`).
- A single result is capped at 100,000 characters of JSON, about 25,000 tokens (`NCP_MCP_MAX_RESULT_CHARS`).
  Beyond that, only the first list items are kept and `truncated` explains why. With several calls, `ncp_read` splits this
  budget across them. If a result was cut, use `fields` to keep only the columns you need, or narrow the query.
- Every tool carries the standard MCP hints (`readOnlyHint` / `destructiveHint`). In your client's
  permission settings we recommend **allowing `ncp_read`, and asking every time for `ncp_write`**.
  (Claude Code example: `mcp__ncloud__ncp_read` in `permissions.allow`, `mcp__ncloud__ncp_write` in `permissions.ask`)
- Signed requests are sent only to the selected zone's API gateway domains (`*.apigw.ntruss.com` etc.).
- Keys never appear in error messages or results. The final permission boundary is the sub-account
  permissions of the access key, so we recommend **a sub-account key with read-only permissions**.

## Installation

Requires Python 3.10+ and [uv](https://docs.astral.sh/uv/).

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

## Credentials

The server reads `~/.ncloud/configure` (INI), the same file the Ncloud CLI uses. Each section is one profile.

```ini
[mycompany-pub]
ncloud_access_key_id = <access key>
ncloud_secret_access_key = <secret key>
ncloud_zone = pub

[customer-a-gov]
ncloud_access_key_id = <gov access key>
ncloud_secret_access_key = <gov secret key>
ncloud_zone = gov
```

**Profile rules** (a profile that breaks one is not used; `ncp_profiles` lists it under `disabled` with the reason)
- `ncloud_zone` (`pub`, `gov` or `fin`) is required.
- Profile names use lowercase letters, digits and hyphens, and **must end with the zone** (`-pub`, `-gov`, `-fin`),
  so the zone is visible from the name alone. For the same reason `[DEFAULT]` cannot be used.
- With two or more profiles, every call must name its `profile`. There is no default profile.
- Usable profile names are written into the tool definitions as choices when the server starts.
  Restart the MCP server after changing profiles.
- `ncp_profiles(verify=true)` asks STS (`caller-identity`) which NCP account and user each key really belongs to, in every zone.

The Ncloud CLI can use the same profiles with `--profile <name>`.

- Setting the environment variables `NCLOUD_ACCESS_KEY`, `NCLOUD_SECRET_KEY` and `NCLOUD_ZONE` adds an `env-<zone>` profile.
  If the file has a profile of the same name, the environment variables win and `config_warnings` says so.
- `NCP_MCP_CONFIG` changes the location of the config file. `ncp_profiles` shows the file it read as `source`;
  a file named by `NCP_MCP_CONFIG` that is missing, a directory, or not valid INI (with the line number and
  section, never the line itself) is reported under `disabled`.
- A key with a non-ASCII character, whitespace, a quote or a control character disables its profile
  (usually a copy-and-paste error); the reason names the key, never its value.

## Configuration

All settings are environment variables of the server process.

| Variable | Default | Description |
|---|---|---|
| `NCP_ALLOW_WRITE` | off | `true` (or `1`, `yes`) registers `ncp_write` |
| `NCP_WRITE_ALLOWLIST` | empty | Comma-separated write entries, `[METHOD ]service:action` (see [Safety](#safety)). No wildcards |
| `NCP_MCP_EXTRA_SERVICES` | empty | Comma-separated `zone:service` entries for shared-gateway services that are not listed (see [below](#services-that-are-not-listed)). Zone and service are read without case and spaces. No wildcards |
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

## Service endpoints

The host and path differ by zone. A service that is not listed for a zone is rejected.

| Service | Public (`pub`) | Government (`gov`) | Financial (`fin`) |
|---|---|---|---|
| Shared gateway (`/<service>/v2/<action>`) | `ncloud.apigw.ntruss.com` | `ncloud.apigw.gov-ntruss.com` | `fin-ncloud.apigw.fin-ntruss.com` |
| `billing` | `billingapi.apigw.ntruss.com/billing/v1` | `billingapi.apigw.gov-ntruss.com/billing/v1` | `billingapi.apigw-pub.fin-ntruss.com/billing/v1` |
| `subaccount` | `subaccount.apigw.ntruss.com/api/v1` | `subaccount.apigw.gov-ntruss.com/api/v2` (Sub Account API v2) | - |
| `sts` | `sts.apigw.ntruss.com/api/v1` | `sts.apigw.gov-ntruss.com/api/v1` | `sts.apigw.fin-ntruss.com/api/v1` |
| `vnks` | `nks.apigw.ntruss.com/vnks/v2` | - | - |
| `vses` / `vses2` | `vpcsearchengine.apigw.ntruss.com/api/v1`, `/api/v2` | - | - |
| `vcdss` | `clouddatastreamingservice.apigw.ntruss.com/api/v1` | - | - |
| `sourcecommit`, `sourcebuild`, `sourcepipeline` | `<service>.apigw.ntruss.com/api/v1` | - | - |
| `vsourcedeploy`, `vsourcepipeline` | `vpcsourcedeploy.apigw.ntruss.com/api/v1`, `vpcsourcepipeline.apigw.ntruss.com/api/v1` | - | - |

Services on the shared gateway, per zone:

- `pub`: autoscaling, cdn, clouddb, loadbalancer, server, vautoscaling, vcache, vhadoop, vloadbalancer, vmongodb, vmssql,
  vmysql, vnas, vpc, vpostgresql, vredis, vserver
- `gov`: server, vautoscaling, vcache, vloadbalancer, vmongodb, vmssql, vmysql, vnas, vpc, vpostgresql, vredis, vserver
- `fin`: vautoscaling, vcache, vloadbalancer, vmongodb, vmssql, vmysql, vnas, vpc, vpostgresql, vredis, vserver

### Services that are not listed

A service is listed only when its API address is documented (the NAVER Cloud API guides, the official SDK, or for the
government Classic `server` a verified call). Everything else is rejected so that a typo never sends a signed request to
an unknown host. `src/ncp_mcp/endpoints.py` is the source of the tables above.

`NCP_MCP_EXTRA_SERVICES="zone:service,..."` (for example `"gov:cdn"`) adds a service **on the shared gateway only**:
it is called at `https://<zone gateway>/<service>/v2/<action>` with the same signing. It cannot add a service with its own
host, path or signing. Object Storage, for example, has an S3-compatible API on its own host and cannot be reached this way.
The read-only and write rules apply to extra services too. Wildcards (`gov:*`) are not supported, and entries
that cannot be read are listed under `config_warnings` in `ncp_profiles`.

## API guide spec

`ncp_search_docs` and `ncp_get_doc` read `src/ncp_mcp/data/ncp_docs.json`, bundled in the package. It lists, for the
services this server can call in all three zones, each action's method, path and parameters (names, types, required flags,
allowed values, defaults), taken from the NAVER Cloud API guides. It holds no description text: each answer links to the
guide page. The tools never use the network. See [CONTRIBUTING.md](https://github.com/revert12/ncloud-mcp-server/blob/main/CONTRIBUTING.md) for how it is refreshed.

## Development

```sh
uv sync
uv run pytest
```

See [CONTRIBUTING.md](https://github.com/revert12/ncloud-mcp-server/blob/main/CONTRIBUTING.md) for setup, the pre-commit secret scan, and how the read-only guard is verified.

## License

MIT
