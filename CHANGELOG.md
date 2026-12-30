# Changelog

All notable changes to ncloud-mcp-server (formerly ncp-mcp) are listed here, newest first.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
While the version is 0.x, a new minor version (0.x → 0.(x+1)) may need changes in
your configuration. Those entries are marked **Breaking**.

## [Unreleased]

### Changed
- Internal cleanup, no change in behaviour, results or messages:
  - `client._paginate` is split into one function per list shape (shared-gateway `totalRows`,
    REST `items`/`hasNext`, other lists) with one helper for the paging info.
  - `NCP_MCP_EXTRA_SERVICES` and `NCP_WRITE_ALLOWLIST` share their entry splitting, shape
    checks, problem list and service-key pattern (`guard.py`).
  - `scripts/make_docs_spec.py` uses `docmap.node_for` and `docmap.fix_uri` instead of its own
    copies (the generated spec is byte-for-byte the same).
  - Tests share their config, fake-gateway and query-string helpers (`tests/helpers.py`) and
    one autouse fixture in `tests/conftest.py`.
  - `client.call` (151 lines) is split into argument checks (`_checked_args`), service
    resolution (`_target`), the read/write guard (`_guard`, moved unchanged, same order) and
    result building (`_result_head`, `_error_result`, `_data_result`).
- `scripts/make_docs_spec.py` refuses a zone that lacks a key it reads (`version_slug`,
  `checked_at`, `docs`; `slug`, `title`, `path`, `endpoints` of an operation) with an error
  naming the zone and document, exit code 1 and nothing written, instead of a `KeyError`
  traceback.
- `scripts/refresh_sdk_apis.py` writes `tests/data/ncp_sdk_apis.txt` through a temporary file
  (`make_docs_spec.write_atomic`), so an interrupted refresh leaves the old list.

### Documentation
- The READMEs are a quick start (install, credentials, register, ask) with a short tool table
  and safety summary. The full text moved, unchanged, to `docs/`: tools, safety, credentials,
  configuration (all settings, write audit log) and services, each in English and Korean.

## [0.9.4] - 2026-12-30

No tool argument changes. `ncp_write` results can carry a new `warning` field, and some write
outcomes are recorded as `unknown` instead of `error` in the audit log.

### Fixed
- `ncp_write` cancelled while its request is in flight (the client cancels the tool call, or the
  server stops) is now written to the audit log as `unknown`. The line was missing, although NCP
  may have applied the write.
- `ncp_write` that fails inside the server after NCP answered (e.g. while shaping the result) now
  says the request may or may not have been applied, instead of "the request was not completed".
  The audit log already recorded it as `unknown`.
- `ncp_write` answered with HTTP 502 or 504 by the API gateway is recorded as `unknown` (was
  `error`) and its result carries `warning`: the service may have applied it before the gateway
  gave up. 500, 503 and other statuses are unchanged.
- The audit log is written with LF line endings on Windows too (it was CRLF).
- A cut error body no longer suggests `fields` (they shape lists, not error bodies); its reason
  says `the error body exceeded ...; error is cut JSON text`.
- Docs: the README tool table said `verify=true` works for pub profiles only (all zones since
  0.9.3); the server instructions gave the shared gateway as `ncloud.apigw.<zone>`, which is not
  the government or financial host.

### Added
- Internal errors are logged to stderr with the exception type and the file, line and function of
  each frame, never the exception's message or values (they can hold request data).
- README and `audit.py` describe the `target` of a rejected write (`service:action`).

### Changed
- `pydantic>=2.12` is a declared dependency: `server.py` uses `pydantic_core` directly, which only
  came in through `mcp`.

## [0.9.3] - 2026-12-30

### Added
- `sts` in the financial zone: `sts.apigw.fin-ntruss.com/api/v1`. `ncp_profiles(verify=true)`
  now confirms the key owner in every zone, and `ncp_search_docs` / `ncp_get_doc` list the
  financial STS pages. The financial guide's STS overview names
  `subaccount.apigw.fin-ntruss.com`, but all four STS operation pages use
  `sts.apigw.fin-ntruss.com`, as the public and government overviews do; the overview is
  taken as a typo. Not checked by a live call.

## [0.9.2] - 2026-12-30

### Added
- `sts` in the government zone: `sts.apigw.gov-ntruss.com/api/v1` (the government API guide
  documents Secure Token Service there). `ncp_profiles(verify=true)` now confirms the key
  owner of `gov` profiles, and `ncp_search_docs` / `ncp_get_doc` list the government STS
  pages (#22). Not checked by a live call. Standardized STS v2 (`/api/v2`) is not connected.

### Changed
- Docs spec regenerated from the API guides of 2026-12-27 (government guide release-20261217):
  1,741 operations (was 1,679). Besides government STS, 27 Sub Account and 30 VPC operations
  are new in the government guide, and `POST /clusters/{uuid}/addons/{addonRef}/canary` (vnks)
  is now documented, so it left `tests/data/ncp_sdk_apis.txt` (83 → 82 rows).
- `ncp_profiles(verify=true)` on a zone without `sts` (now only `fin`) says
  `NCP STS is not on this zone's service list` instead of `documented for pub only`.

## [0.9.1] - 2026-12-06

No tool argument or default changes, and no result field is renamed or removed (new fields
are listed under Added and Fixed). Some calls that used to pass are now refused because they
could have changed resources or returned credentials, or could not have worked; they are
marked **More calls are blocked**. Every API in the API guides (all zones) and the SDK list is
classified as before.

### Fixed
- **More calls are blocked (safety).** On REST-style services a GET path segment that starts
  with a verb NCP's state-changing actions use (`restart`, `stop`, `delete`, ... taken from the
  API guides and the SDK) is a write in any case and with or without `-`, `_` or `.`:
  `restartkafkaservice`, `RestartKafkaService`, `RESTARTKAFKASERVICE`, `_restartKafkaService`
  and `restart-kafka-service` were classified as reads, so `ncp_read` sent them (if NCP matches
  paths without regard to case, that would restart the service; not verified). Side effect: an
  undocumented REST read whose segment starts with such a verb (e.g. a `/settings` path, `set`)
  is refused by `ncp_read` too; documented nouns of this kind (`addons`, `addon-configs`,
  `import`, `timezone`) pass. Shared-gateway rules are unchanged.
- **More calls are blocked (safety).** Credential reads are recognized without case, `-`, `_`
  and per dot-separated part: `kubeconfig.yaml`, `kube-config` and `.kubeconfig` were sent.
- **More calls are blocked (safety).** An action with a segment that is only dots or ends with a
  dot (`/clusters/u1/kubeconfig.`, `/sub-accounts/./1`) is invalid: httpx dropped `.` segments,
  so the path sent differed from the path signed. An action check no longer accepts a trailing
  newline.
- **More calls are blocked (safety).** A key with a non-ASCII character (which crashed signing
  with an internal error), whitespace, a quote or a control character disables its profile, with
  the reason under `disabled`; the value is never shown.
- **More calls are blocked (safety).** A `profile` of `""`, `0`, `[]` or another non-string in an
  `ncp_read` call item (or `""` at the top level or in `ncp_write`) is an error; it used to fall
  back to the default profile. `null` still means "not given".
- `client.call` refuses an unknown `mode` instead of skipping every guard (not reachable from
  the tools).
- A REST read blocked because of a camelCase segment (`/repository/myRepo`) now says which
  segment, the REST rule, and how to call it through `ncp_write`; the message described only
  the shared-gateway rule.
- Automatic paging (shared gateway) marks the list incomplete (`complete: false` with a reason)
  when a page repeats the previous one (the API ignored `pageNo`), names another list, holds no
  list, or the pages add up to more items than `totalRows`. These were reported as complete.
- A network error or HTTP error on a later page keeps the pages already received, with
  `complete: false` and the failure (and the API's error body, cut to 200 characters) in
  `reason`; the whole call used to fail. Sub Account paging no longer says "page 1 failed with
  HTTP 200" for a page of an unexpected shape.
- `totalRows` (and `totalElements`, `totalCount`, `totalItems`, `total`) given as a number in a
  string (`"5"`) is read as a number; before, the result lost its completeness information.
  A `totalRows` that is not a count (`true`, `"abc"`, `-1`) gives `complete: null` with the
  reason.
- `pageNo`, `pageSize`, `page` and `size` of `null` or `""` count as not given (and are not
  sent); before, `pageNo: null` made the result "one page only".
- An error response's JSON body is capped like any result (a 300,000-character error body was
  returned whole). A body that is not JSON and was cut to 2,000 characters now carries
  `truncated` saying so.
- A write whose connection breaks after the request may have been sent (`ReadError`,
  `RemoteProtocolError`, ...; not `ConnectError`) says it may or may not have been applied, as a
  timeout does.
- A `Retry-After` header such as `²` no longer ends the call with an internal error.
- `ncp_read`, `ncp_write` and `ncp_profiles(verify=true)` report an HTTP client that cannot be
  created (e.g. a SOCKS proxy without `httpx[socks]`) with the cause, instead of the MCP error
  "Error executing tool". `ncp_profiles` reports a failure to load profiles the same way.
- `ncp_profiles(verify=true)` reports an unexpected STS answer (HTML, empty body, an array, an
  object without `id`) as an error instead of `identity: {"id": null, ...}`, and answers
  `verify not available in this zone` for `gov` and `fin` profiles (no STS there).
- Credentials file: a file named by `NCP_MCP_CONFIG` that does not exist, or a path that is a
  directory, is reported under `disabled` (it gave no profiles silently). A parse error gives the
  line numbers and section, never the line. A missing home directory no longer stops the server
  from starting: it is reported, and `NCLOUD_*` profiles still work. The "no usable credential
  profile" error names the file actually used.
- An invalid `ncloud_zone` / `NCLOUD_ZONE` is shown only when it is a short word; a longer value
  (a secret pasted into the wrong field) is described by its length, and an invalid
  `NCLOUD_ZONE` no longer becomes part of the profile name. `access_key` in `ncp_profiles` shows
  its first four characters only when the key has at least eight.

### Added
- `ncp_profiles` gives `source`, the credentials file that was read (`null` if none), and
  `config_warnings` when there is something to report: `NCP_WRITE_ALLOWLIST` and
  `NCP_MCP_EXTRA_SERVICES` entries that could not be read (no `:`, quotes, `;` between entries,
  wildcards, an unknown zone or method), verbatim with the reason, and an `env-<zone>` profile
  that replaces a file profile of the same name. A write refused by the allowlist mentions
  unrecognized entries. Zone and service in `NCP_MCP_EXTRA_SERVICES` are read without case and
  surrounding spaces (`PUB : CDN` = `pub:cdn`). Wildcards are not supported (now documented).
- Write audit log: with `NCP_MCP_AUDIT_LOG=<file>`, each `ncp_write` call appends a JSON line
  with the time (UTC), profile, zone, method, host and path, the **names** of parameters and
  body fields (never their values), status, NCP `requestId` and the result (`ok`, `error`,
  `unknown` for an outcome that may have been applied, `rejected` for a call refused before
  sending). Off by default. A line that cannot be written adds `audit_warning` to the result and
  changes nothing else.
- README: one table of every environment variable with its default (including
  `NCP_MCP_TIMEOUT`, `NCP_MCP_RETRIES`), and examples for `claude mcp add -e` and `.mcp.json`
  `"env"`.

### Changed
- Read requests share one HTTP client for the server's lifetime (opened in the MCP lifespan) and
  reuse its connections. Measured with a fake gateway: an `ncp_read` call went from 21.6 ms to
  1.2 ms of client overhead (client setup, not counting the TCP/TLS handshake now saved per
  call). `ncp_write` still opens a new connection per call: a write is never retried, so a
  reused connection the gateway had closed would end as "may or may not have been applied".
- Automatic paging on the shared gateway requests the remaining pages together (within
  `NCP_MCP_CONCURRENCY`) and merges them in page order; 50 pages remain the limit and each page
  is still retried on 429/5xx. Measured: 10 pages at 0.2 s each went from 2.3 s to 0.6 s.
  Sub Account paging (`hasNext`) stays one page at a time.
- The docs search index is built in a background thread once the server runs (about 0.1 s):
  a first `ncp_search_docs` after that took 70-170 ms and now takes about 6 ms; server start is
  unchanged (building it at import would add about 6% to every start).
- The `ncp_profiles` description says that `verify` works for pub profiles: the tool
  definitions grew by 30 characters. Tool input schemas are unchanged.

## [0.9.0] - 2026-12-05

### Changed
- **Breaking:** `ncp_read` results are shorter: metadata that repeated in every result is
  given once or left out. The API's response body (`data`) is unchanged, `requestId` and
  `returnCode` included. Measured on `server.mcp.call_tool` with a fake gateway: ten
  `getRegionList` calls in one request went from 5,325 to 3,742 characters (−30%; the
  metadata outside `data` from 2,435 to 852, −65%). If you read these results with your own
  code, move the fields as follows:

  | 0.8.3 | 0.9.0 |
  |---|---|
  | `results[i].profile`, `results[i].zone` | Top-level `profile`, `zone` when every result that has one shares it; otherwise still on each result |
  | `results[i].request` = `GET https://<host>/<path>` | `results[i].request` = `GET /<path>` and `host` (top level when shared by all results, otherwise on each result) |
  | `results[i].read_only` (always `true`) | Removed |
  | `results[i].pages` | Removed; `paging.pages` gives the number of pages when `paging` is present |
  | `results[i].paging` when the first response held the whole list (`auto: false`, `complete: true`, `pages: 1`) | Removed. `paging` stays whenever pages were fetched automatically, or the list is incomplete (`complete: false`) or of unknown completeness (`complete: null`) |
  | `results[i].truncated` | Unchanged |

  A result that failed before a request was sent (for example an unknown profile) has no
  `profile`, `zone` or `host`, and is not counted when deciding what goes to the top.
- **Breaking:** `ncp_write` results no longer carry `pages` (always 1), and a credential read
  sent through `ncp_write` drops `paging` under the same rule as above. `request` stays the
  full URL and `read_only` stays, because a write result is single and is what gets reviewed.

### Added
- `ncp_read` calls take `"table": true` together with `fields`: the list comes back as
  `{"columns": [...], "rows": [[...], ...]}`, one row per item in column order, instead of
  one object per item. The default is still a list of objects. `table` without `fields` is
  rejected before any request (`table=true needs 'fields'`). The result size limit trims rows
  like items: `truncated.returned` and `paging.returned` give the rows kept. Measured: 40
  servers with four fields went from 4,347 to 1,872 characters (−57%).
- The `ncp_read` description and the server instructions mention `table` and the result
  shape. The tool definitions grew by 232 characters and the instructions by 34. The tool
  input schema is unchanged (`calls` items are free-form objects).

## [0.8.3] - 2026-12-05

### Fixed
- A large `ncp_read` list result is trimmed to the items that fit again. With many small items
  (for example 1,200 servers of four fields each under a 20,000-character limit) the result
  came back as a cut JSON string instead of a list, because the `truncated` note added after
  trimming pushed it over the limit. Now `truncated.returned` and `paging.returned` both give the
  number of items kept, and `paging.complete` is `false`.
- `NCP_MCP_CONCURRENCY` now sets how many requests `ncp_read` runs at once. It was held at 5
  by a second, fixed limit, whatever the setting.
- When the bundled docs spec cannot be read (missing, empty, not JSON, rows without required
  fields), a 400 or 404 from `ncp_read` / `ncp_write` keeps the API's own error body; the call
  used to end as `internal error (...); the request was not completed`. `ncp_search_docs` and
  `ncp_get_doc` answer `cannot read the packaged docs spec: <reason> (reinstall the package)`.
- `ncp_search_docs` refuses a query longer than 200 characters. A very long query kept the
  server busy for tens of seconds. A word repeated in a query counts once.
- `ncp_search_docs` ranks the usual list operation first for common queries. Before:
  `서버 목록` gave `getServerSpecList`, `로드밸런서 목록` `getLoadBalancerRuleList`,
  `레디스 목록` `addCloudRedisUserList`, `MySQL 인스턴스 목록` Classic `getInstanceTagList`,
  `DB 목록` `getDbServerLogList` and `routing table` `createRouteTable`. Words such as `get`,
  `list`, `instance` and `cloud` in an action name no longer count against it, a product name
  is read whole (`MySQL`, `PostgreSQL`, `k8s`; `k8s` was split into `k`, `8`, `s`), a query
  naming a database service matches its actions (`DB`, `MySQL`), and `routing` matches `route`.
- Docs spec: query parameters of Cloud DB for Cache (`vcache`, `vredis`) were shown as
  `@header` (253 parameters in 114 operations). The guide puts them under a smaller
  "request query parameters" heading below "request headers", which the spec builder now reads.
- Docs spec: three operations whose path in the guide is mistyped are left out instead of
  being listed under a wrong action: gov `vloadbalancer` `/vloadbalancer/v2getLoadBalancerListenerList`
  (no slash after the base; the correct action is not in the gov guide), pub `vnks`
  `DELETE /clusters/{uuid}/clusters/{uuid}` and `GET /option/version/option/version` (path
  written twice). Calls are not affected: `ncp_read` / `ncp_write` take any action.
- Docs spec refreshed from the guides as of 2026-12-05 (1,679 operations).

### Changed
- Tool results are sent as compact JSON text, without the indentation the MCP SDK added.
  The text holds the same fields and values. Measured on `server.mcp.call_tool`: a large
  `ncp_read` list is about 50% shorter, an `ncp_search_docs` answer about 33%. The result size
  limit (`NCP_MCP_MAX_RESULT_CHARS`) now holds for the text the client receives; with
  indentation the text was up to about twice the limit. Structured content
  (`structuredContent`) and the output schemas are unchanged.
- When an action exists in a Classic service and its VPC counterpart (`server` / `vserver`,
  `loadbalancer` / `vloadbalancer`, `autoscaling` / `vautoscaling`) with the same score,
  `ncp_search_docs` lists the VPC one first.
- `scripts/make_docs_spec.py` (for contributors) checks its input before writing the bundled
  spec: a full spec of another `format`, a missing zone, or a zone with no operations stops it
  with exit code 1 and nothing written. Actions that look wrong (an invalid path, a service base
  left in the action such as `/vloadbalancer/v2getLoadBalancerListenerList`, a path that repeats
  itself such as `/option/version/option/version`) and parameters without a name are reported
  and left out (`--keep-suspect` keeps such actions). The spec file is written to a temporary
  file first and then moved into place.

## [0.8.2] - 2026-12-05

### Fixed
- A `~/.ncloud/configure` file that starts with a UTF-8 byte order mark is read normally.
  Windows PowerShell 5.1 writes one (`Out-File -Encoding utf8`), and every profile in such a
  file was disabled with `cannot parse configure: MissingSectionHeaderError`.
- A credentials file that is not UTF-8 text, or that cannot be opened, no longer stops the
  server from starting. `ncp_profiles` reports it under `disabled`
  (`cannot read configure: not UTF-8 text (save the file as UTF-8)`), and profiles from
  environment variables still load. A file that could not be opened was previously ignored
  without a message.

## [0.8.1] - 2026-12-05

### Changed
- Internal restructuring only, no behavior change: result shaping (list detection, `fields`
  projection, result size capping) moved from `client.py` to the new module `ncp_mcp.shape`,
  and the 400/404 doc hint is now the public function `docs.hint` instead of client code
  that used private `docs` helpers.

## [0.8.0] - 2026-12-02

### Added
- `ncp_search_docs` and `ncp_get_doc`: find an action by name or words (English or Korean), then
  see its HTTP method, parameters (type, required, allowed values, defaults), guide page, and
  whether `ncp_read` or `ncp_write` runs it. Both work offline, need no credentials, and are
  marked read-only and closed-world for MCP clients.
  Korean queries work through a small Korean-to-English word table (`서버 인스턴스 목록` finds
  `getServerInstanceList`), and words match whole, not as substrings. `ncp_get_doc` also takes a
  concrete path (`/clusters/abc/kubeconfig`). For `clouddb` and `vses` (`/api/v1`), which the
  guides do not document, it says so. Where a guide page gives no method (public Classic Auto
  Scaling), it shows `GET|POST`, which the shared gateway takes, and says the page states none.
  The two tool definitions add about 2,000 characters (roughly 500 tokens) to every conversation.
- A docs spec bundled in the package (`src/ncp_mcp/data/ncp_docs.json`, about 1.1 MB, 70 KB
  compressed): the operations of the NAVER Cloud API guides, public, government and financial
  zones, that the allowed services can call. Facts only (method, path, parameter names, types,
  required flags, allowed values, defaults), no description text; answers link to the guide page.
  Other regions' pages (Singapore, Japan, government south) are left out.
  Four government-zone Cache pages list Redis actions under `/vcache/v2` (for example
  `addCloudRedisUserList`); every other Redis action in all three guides, and the SDK, is under
  `/vredis/v2`, so they are treated as typos and connected to `vredis` (`docmap.URI_FIXES`).
  The Cache pages document `vcache` and `vredis` in one page with one parameter table each; each
  service gets its own table, matched by parameter names (`cloudCache...` / `cloudRedis...`).
  Four financial-zone operations whose two tables cannot be told apart show no parameters and
  point to the guide page.
  How it is built and refreshed: CONTRIBUTING.md.
- **Allowed services:** `vcache` in the public zone (Cloud DB for Cache API v2, `/vcache/v2`, which
  also manages Valkey; `vredis`, API v1, Redis only, stays) and `vnas` in the financial zone
  (`/vnas/v2`). The government and financial zones already allowed both Cache versions.
  `NCP_MCP_EXTRA_SERVICES="fin:vnas"` is no longer needed. If you limit what the server may
  call by service, review these two.
- **Allowed services:** Classic `server` in the government zone (#12). The government guide has no
  pages for it, but a signed `getAccessControlGroupList` on `ncloud.apigw.gov-ntruss.com/server/v2`
  returns 200, and Classic servers, ACGs and port forwarding rules are not visible through
  `vserver`. `NCP_MCP_EXTRA_SERVICES="gov:server"` is no longer needed. `ncp_get_doc` points to
  the public guide for it.
- A 400 or 404 from `ncp_read` / `ncp_write` carries a `hint` from the docs spec (#8): the
  `ncp_get_doc` call that shows the required parameters, or up to three similar documented actions
  (`billing` `getContractSummaryList` → `/cost/getContractSummaryList`).

### Changed
- The read-only guard is tested against every connected API guide operation in all three zones,
  not only the public-zone SDK list. This found three state-changing GETs of Search Engine
  Service (`restartSearchEngineCluster`, `stopDataImportJob`, `releaseSnapshotScheduling`
  under `/api/v2`). The guard already blocked them; they are now in the test's explicit list.
- The official Go SDK stays as a supplement for the guard tests: `tests/data/ncp_sdk_apis.txt`
  keeps only the SDK APIs the guides do not document (`clouddb`, `vses` at `/api/v1`, and some
  single actions). `scripts/refresh_sdk_apis.py` replaces `scripts/refresh_sdk_apis.sh`.
- `endpoints.py` names the API guides as the source of the service addresses; only `clouddb` and
  `vses` rest on the SDK READMEs.
- README: the service endpoint table lists each zone's host and path (#9: financial gateway
  `fin-ncloud.apigw.fin-ntruss.com`, financial billing `billingapi.apigw-pub.fin-ntruss.com`,
  government Sub Account `/api/v2`), the shared-gateway services per zone, why other services are
  rejected, and what `NCP_MCP_EXTRA_SERVICES` can add (shared-gateway services only) (#8).
- README install commands use PyPI (`uvx ncloud-mcp-server@0.8.0`) instead of a git tag.

### Fixed
- `fields` works on more list shapes (#10): a lone list at the top level or one level down
  (`vnks` `/clusters` → `{"clusters": [...]}`, `sourcecommit` `/repository` →
  `{"result": {"total", "repository"}}`). Large results of these shapes are cut by list items too.
  `paging` reports them: with a `total` field, an incomplete first page is `complete: false`;
  without one, `complete: null` and the reason. When no single list is found, `fields_note` says the
  data is returned whole.

### Removed
Development files only; nothing that runs in the server. Each is in git at the `v0.7.0` tag:
- `tests/test_sdk_apis.py`, replaced by `tests/test_guard_apis.py`:
  `git show v0.7.0:tests/test_sdk_apis.py`
- `scripts/refresh_sdk_apis.sh`, replaced by `scripts/refresh_sdk_apis.py`:
  `git show v0.7.0:scripts/refresh_sdk_apis.sh`
- 593 of the 676 rows of `tests/data/ncp_sdk_apis.txt` (the ones the guides now document); the full
  list: `git show v0.7.0:tests/data/ncp_sdk_apis.txt`

## [0.7.0] - 2026-11-19

### Changed
- **Breaking:** the package and its command are renamed from `ncp-mcp` to `ncloud-mcp-server`.
  The Python module stays `ncp_mcp`.
- **Breaking:** `ncp_call` and `ncp_batch` are merged into one read tool, `ncp_read`. It takes
  `calls`, a list of 1 to 50 items with the same keys as before (`service`, `action`, and
  optionally `params`, `fields`, `paginate`, `profile`), and always returns
  `{count, failed, results}`. A single call gets the whole result budget.
  Tools are now split only by effect (read or write), which is how MCP clients grant permissions.
  To migrate:
  - `ncp_call(service=..., action=..., ...)` becomes `ncp_read(calls=[{"service": ..., "action": ..., ...}])`.
  - `ncp_batch(calls=[...])` becomes `ncp_read(calls=[...])`.
  - In client permission settings, replace `mcp__<name>__ncp_call` and `mcp__<name>__ncp_batch`
    with `mcp__<name>__ncp_read`, where `<name>` is the name you registered (Claude Code naming; other clients differ).

### Added
- Releases are published to PyPI as `ncloud-mcp-server` by the `tag-release` workflow
  (Trusted Publishing, no API token).
- README: one-line install for Claude Code (`claude mcp add ... --scope user`) with the scope options.
- `CHANGELOG.md`, and a release step in `CONTRIBUTING.md` to keep it updated.

### Fixed
- The credential config is read once per `ncp_read` request instead of once per item.
  Before, a 50-call `ncp_batch` read `~/.ncloud/configure` 50 times, and an edit made while it
  ran could give its items different profiles. Each request still reads the config, so key
  changes apply without a restart.

## [0.6.0] - 2026-11-19

### Added
- Result size cap: `NCP_MCP_MAX_RESULT_CHARS` (default 100,000 characters of JSON).
  List responses keep the leading items that fit, other responses become cut JSON text.
  `truncated` says why and suggests `fields`. `ncp_batch` splits the budget across its
  calls (at least 5,000 each).
- `CONTRIBUTING.md`: setup, how the guard is verified, how to refresh the SDK snapshot,
  the NCP API facts the code relies on, and the release steps.
- `tests/data/ncp_sdk_apis.txt` (676 APIs from the official Go SDK), `scripts/refresh_sdk_apis.sh`,
  and tests that every read passes, every write and state-changing GET is blocked, and the
  list of credential-returning reads is exact.

### Changed
- **Breaking:** `NCP_WRITE_ALLOWLIST` entries take an optional method: `METHOD service:action`.
  Without a method only GET is allowed, so allowing POST on a REST path no longer allows
  DELETE on it. REST entries that were used with POST/PUT/DELETE must now name the method.
  The block message shows the entry to add.
- Shared-gateway actions accept GET and POST alike (checked against the API docs and the SDK),
  so an entry such as `vserver:stopServerInstances` allows both. REST services keep distinct methods.
- Paging parameters (`pageNo`, `pageSize`, `page`, `size`) are validated before any request.
  A bad value gives a clear error instead of "internal error".

### Fixed
- `paginate` must be a JSON boolean. `ncp_batch` treated the string `"false"` as true.
- `GET /timeZone` (sourcepipeline, vsourcepipeline) is a read but was blocked because
  "time" looked like a verb.

## [0.5.0] - 2026-11-19

### Added
- `README.en.md` and language links between the two READMEs.

### Changed
- **Security:** deny-by-default read-only guard. A shared-gateway action counts as read-only
  only when it is a single verb-first camelCase segment with a read verb. Lowercase, PascalCase
  or nested variants (`terminateserverinstances`, `TerminateServerInstances`,
  `terminateServerInstances/x`) were classified as reads before and are now treated as writes.
- **Security:** a REST-style path is a write if any segment, not only the last one, starts
  with a non-read verb. vcdss and vses change state over GET (`restartKafkaService`,
  `stopDataImportJob`, ...), which the old last-segment rule let through `ncp_call`.
- `getRootPassword`, `getRootPasswordServerInstanceList` and the NKS `kubeconfig` return
  credentials. `ncp_call` and `ncp_batch` refuse them. They can be called only through
  `ncp_write` with an `NCP_WRITE_ALLOWLIST` entry.

## [0.4.0] - 2026-11-19

### Added
- Per-zone service allowlist built from the official NCP API docs and SDK
  (government Sub Account uses `/api/v2`, financial billing has its own host, STS is public zone only).
- `ncp_write` also needs an `NCP_WRITE_ALLOWLIST` `service:action` entry.
- Read-only calls retry on 429, 5xx and timeouts with backoff and `Retry-After`.
  Writes are never retried and report an unknown outcome on timeout.
- Process-wide concurrency limit, configurable timeout and retries.
- Input validation and per-item isolation in `ncp_batch`.
- Mocked-transport tests (45 at the time).
- `tag-release` workflow: tags `main` as `v<version>` when the tag is missing.

### Fixed
- Paging follows verified rules: `pageNo` 0 and 1 both mean the first page, and with `pageNo`
  the `totalRows` is the page count. Lists are refetched page by page and `paging.complete`
  is reported. Sub Account v1 uses `hasNext` paging.
- An incomplete first page is reported for other list shapes (`totalElements` etc.).

## [0.3.0] - 2026-11-19

No git tag exists for this version.

### Changed
- **Breaking:** profiles need an explicit `ncloud_zone` and a name ending with `-<zone>`.
  Profiles that break the rules are disabled and reported in `ncp_profiles`.
- **Breaking:** `profile` is required when more than one profile exists. There is no default profile.
- Valid profile names are fixed into the tool schema at startup.

### Added
- `ncp_profiles(verify=true)` shows which account and user a key belongs to (STS `caller-identity`).

## [0.2.0] - 2026-11-19

### Changed
- **Breaking:** `ncp_call` and `ncp_batch` are read-only. Changes go through `ncp_write`,
  which is registered only when the server starts with `NCP_ALLOW_WRITE=true`.

### Added
- MCP tool annotations (`readOnlyHint`, `destructiveHint`).
- `fields` option keeps only the selected keys of list items (dot paths).

## [0.1.0] - 2026-11-19

### Added
- First release: `ncp_profiles`, `ncp_call` and `ncp_batch`.
- Signature v2 (HMAC-SHA256) and `~/.ncloud/configure` profiles for the public, government and financial zones.
- Read-only by default, decided by action name. `NCP_ALLOW_WRITE` enables writes.
- Automatic paging and a gateway host allowlist.
- gitleaks pre-commit hook and GitHub Actions (gitleaks, pytest).

[Unreleased]: https://github.com/revert12/ncloud-mcp-server/compare/v0.9.4...HEAD
[0.9.4]: https://github.com/revert12/ncloud-mcp-server/compare/v0.9.3...v0.9.4
[0.9.3]: https://github.com/revert12/ncloud-mcp-server/compare/v0.9.2...v0.9.3
[0.9.2]: https://github.com/revert12/ncloud-mcp-server/compare/v0.9.1...v0.9.2
[0.9.1]: https://github.com/revert12/ncloud-mcp-server/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/revert12/ncloud-mcp-server/compare/v0.8.3...v0.9.0
[0.8.3]: https://github.com/revert12/ncloud-mcp-server/compare/v0.8.2...v0.8.3
[0.8.2]: https://github.com/revert12/ncloud-mcp-server/compare/v0.8.1...v0.8.2
[0.8.1]: https://github.com/revert12/ncloud-mcp-server/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/revert12/ncloud-mcp-server/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/revert12/ncloud-mcp-server/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/revert12/ncloud-mcp-server/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/revert12/ncloud-mcp-server/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/revert12/ncloud-mcp-server/compare/v0.2.0...v0.4.0
[0.2.0]: https://github.com/revert12/ncloud-mcp-server/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/revert12/ncloud-mcp-server/releases/tag/v0.1.0
