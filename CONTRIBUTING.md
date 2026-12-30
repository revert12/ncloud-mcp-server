# Contributing

Issues and pull requests are welcome. Issues may be written in Korean or English.

## Setup

Requires Python 3.10+ and [uv](https://docs.astral.sh/uv/) 0.13 or newer
(`uv.lock` uses the 0.13 lockfile format; older uv refuses to run, see `[tool.uv]` in `pyproject.toml`).

```sh
uv sync
uv run pytest
git config core.hooksPath .githooks   # run the gitleaks secret scan before each commit
```

The pre-commit hook needs [gitleaks](https://github.com/gitleaks/gitleaks) on your `PATH`
(e.g. `winget install Gitleaks.Gitleaks`, `brew install gitleaks`); without it, commits are blocked.
CI runs gitleaks and `uv sync --locked` too, so a stale `uv.lock` fails the build.

## Read-only guard: how it is verified

`ncp_read` must never change anything, so `src/ncp_mcp/guard.py` only lets
through actions that are **proven** read-only. Read its module docstring first; in short:

- Shared-gateway services (`/<service>/v2/<action>`): a read is one camelCase segment
  starting with a read verb (`getServerInstanceList`). The gateway takes GET and POST alike.
- REST-style services: a write if any path segment starts with a non-read verb.
  Some of these change state over GET (e.g. `vcdss /cluster/restartKafkaService/{id}`).
  A segment is also compared lowercase without `-`, `_` and `.` against `WRITE_VERBS`, the verbs
  NCP's state-changing actions start with, so `restartkafkaservice` is blocked too.
- Reads that return credentials (`getRootPassword`, NKS `kubeconfig`) are blocked too.

These rules are checked against **every known NCP API**, the API guides first:

| File | Purpose |
|---|---|
| `src/ncp_mcp/data/ncp_docs.json` | Every API guide operation connected to an allowlisted service, all three zones (see [API docs spec](#api-docs-spec)) |
| `tests/data/ncp_sdk_apis.txt` | APIs in [ncloud-sdk-go-v2](https://github.com/NaverCloudPlatform/ncloud-sdk-go-v2) that the guides do not document (service, method, path) |
| `tests/test_guard_apis.py` | Every read passes, every write and state-changing GET is blocked, the credential list is exact |
| `scripts/refresh_sdk_apis.py` | Rebuilds the SDK list: the latest SDK minus what the guides document |

The SDK list fills the guides' gaps: services without guide pages (`clouddb`, `vses` at
`/api/v1`) and actions only the SDK has or names differently (`timeZone`, guide
`/trigger/timezone`). Each entry in the test's explicit sets notes its source.

### Refreshing

Do this when NCP adds services or APIs, or before a release that touches the guard.
Refresh the docs spec first, then the SDK list, since it drops what the guides cover:

```sh
uv run python scripts/make_docs_spec.py <full spec .json>
uv run python scripts/refresh_sdk_apis.py
uv run pytest tests/test_guard_apis.py tests/test_docmap.py
```

If tests fail, decide for each API named in the failure:

| The API... | Then |
|---|---|
| is a read the guard blocks | fix `guard.py` (e.g. add the noun to `NOUN_SEGMENTS`, lowercase without `-`, `_` and `.`), or add it to `BLOCKED_READS` if blocking it is intended |
| starts with a verb `WRITE_VERBS` lacks (`test_write_verbs_cover_every_verb_in_the_data` fails) | add the verb to `guard.WRITE_VERBS`, or to the test's noun exceptions if the word is a noun |
| changes state over GET | add it to `STATE_CHANGING_GETS` (the guard should already block it) |
| returns secrets | add its segment to `guard.SENSITIVE` and the pair to `SENSITIVE` in the test |
| belongs to a new service | add the service to `src/ncp_mcp/endpoints.py` with its documented endpoint, and its guide node to `docmap.NODES` |

Commit the refreshed files together with these changes.

## API docs spec

`src/ncp_mcp/data/ncp_docs.json` lists the operations of the NCP API guides (all three zones)
that the allowlisted services can call: method, action (path under the service base),
parameter names, types, required flags, locations, allowed values and defaults. It holds
facts only, no description text; each row links back to its guide page by `slug`.

| File | Purpose |
|---|---|
| `src/ncp_mcp/docmap.py` | Which guide tree node belongs to which service, and how a guide URI becomes an action |
| `scripts/make_docs_spec.py` | Makes the packaged spec from a full parsed guide spec |
| `tests/test_docmap.py` | Connection rules, and the spec checked against the guard |

The full parsed guide spec is built outside this repository. To refresh:

```sh
uv run python scripts/make_docs_spec.py <full spec .json>
```

The report on stderr lists, per zone, operations kept per service and pages under a mapped
node whose URI belongs to no allowlisted service. Lines marked `WARNING` name actions that look wrong
(an invalid path, a service base left in the action, a path that repeats itself) and parameters
without a name; both are left out. The script exits with code 1 and writes nothing when the
full spec has another `format`, lacks a zone of `docmap.NODES`, or yields no operation for one. Read the diff of `ncp_docs.json` before
committing: it is the change log of the connected APIs. When a service is added to
`endpoints.py`, add its guide node to `docmap.NODES` for each zone where it has docs.

## NCP API facts this code relies on

Checked against the API docs. When one of them turns out to be wrong, fix the code and this table.

| Fact | Source |
|---|---|
| Shared-gateway v2 actions accept both GET and POST, reads and writes alike | [getServerInstanceList](https://api.ncloud-docs.com/docs/en/compute-vserver-server-getserverinstancelist), [stopServerInstances](https://api.ncloud-docs.com/docs/compute-vserver-server-stopserverinstances): method `GET \| POST` |
| `pageNo` is 0–N, and 0 and 1 both mean the first page; `pageSize` is 1–1000 and required with `pageNo` | getServerInstanceList request parameters |
| `totalRows` is the total count; without `pageNo` the whole list is returned (live calls show it counts only the page when `pageNo` is given) | [ServerInstanceList type](https://api.ncloud-docs.com/docs/en/common-vapidatatype-serverinstancelist); see the `client.py` docstring |
| Sub Account v1 list: `page` starts at 0, `size` is 1–N (default 10); the response has `items`, `hasNext`, `totalItems` | [Get sub account list](https://api.ncloud-docs.com/docs/en/management-subaccount-getsubaccounts) |

## Releases

Bump the version in both `pyproject.toml` and `src/ncp_mcp/__init__.py`, run `uv lock`,
update the install tag in `README.md`, `README.ko.md`, `docs/configuration.md` and
`docs/configuration.ko.md`, and move the `[Unreleased]` entries
of `CHANGELOG.md` under the new version with its date (mark changes that need a configuration
change as **Breaking**). After the PR is merged,
the `tag-release` workflow (`.github/workflows/tag.yml`) tags `main` as `v<version>`,
runs the tests again, builds the package and publishes it to PyPI as `ncloud-mcp-server`.
Publishing uses PyPI Trusted Publishing (no API token): PyPI trusts repository
`revert12/ncloud-mcp-server`, workflow `tag.yml`. If you rename the repository or the
workflow file, update the publisher on PyPI first. A version number can be uploaded only
once, even after deleting it, so a broken release is fixed with a new version.

Use a new minor version (0.x → 0.(x+1)) when users must change their configuration,
for example the format of `NCP_WRITE_ALLOWLIST`.
