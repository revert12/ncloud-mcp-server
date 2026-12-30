# Safety

[한국어](safety.ko.md) | **English** · [README](../README.md)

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
  [Services that are not listed](services.md#services-that-are-not-listed)).
- Every tool carries the standard MCP hints (`readOnlyHint` / `destructiveHint`). In your client's
  permission settings we recommend **allowing `ncp_read`, and asking every time for `ncp_write`**.
  (Claude Code example: `mcp__ncloud__ncp_read` in `permissions.allow`, `mcp__ncloud__ncp_write` in `permissions.ask`)
- Signed requests are sent only to the selected zone's API gateway domains (`*.apigw.ntruss.com` etc.).
- Keys never appear in error messages or results. The final permission boundary is the sub-account
  permissions of the access key, so we recommend **a sub-account key with read-only permissions**.
- Every `ncp_write` call can be recorded in an audit log: see [Write audit log](configuration.md#write-audit-log).
