# Tools

[한국어](tools.ko.md) | **English** · [README](../README.md)

| Tool | Description |
|---|---|
| `ncp_profiles` | Usable profiles and zones, profiles disabled by the rules (with the reason), whether writes are enabled, the credentials file read, and configuration entries that could not be read. With `verify=true`, shows who owns each key (account ID, login alias, main/sub account). Secrets are never returned |
| `ncp_search_docs` | Finds actions by name or words (English or Korean) in the bundled API guide spec. Works offline, no credentials |
| `ncp_get_doc` | Shows an action's HTTP method, parameters (type, required, allowed values, defaults) and guide page, and whether `ncp_read` or `ncp_write` runs it. Works offline, no credentials |
| `ncp_read` | 1 to 50 **read-only** API calls, run 5 at a time. Handles signing, `responseFormatType=json`, list parameter expansion, automatic paging, and `fields` to return only the fields you need. A failed item does not affect the others |
| `ncp_write` | Calls APIs that create, change or delete resources. **Registered only when the server runs with `NCP_ALLOW_WRITE=true`** |

## Examples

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

## Retries, paging and size limits

- Read requests are retried up to 2 times on 429, 5xx and timeouts (`NCP_MCP_RETRIES`), and concurrent
  requests are limited to 5 (`NCP_MCP_CONCURRENCY`).
- A single result is capped at 100,000 characters of JSON, about 25,000 tokens (`NCP_MCP_MAX_RESULT_CHARS`).
  Beyond that, only the first list items are kept and `truncated` explains why. With several calls, `ncp_read` splits this
  budget across them. If a result was cut, use `fields` to keep only the columns you need, or narrow the query.
