# Services

[한국어](services.ko.md) | **English** · [README](../README.md)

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

## Services that are not listed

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
guide page. The tools never use the network. See [CONTRIBUTING.md](../CONTRIBUTING.md) for how it is refreshed.
