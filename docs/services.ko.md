# 서비스

**한국어** | [English](services.md) · [README](../README.ko.md)

## 서비스 주소

호스트와 경로는 존마다 다릅니다. 그 존에 없는 서비스는 거절합니다.

| 서비스 | 민간(`pub`) | 공공(`gov`) | 금융(`fin`) |
|---|---|---|---|
| 공용 게이트웨이(`/<service>/v2/<action>`) | `ncloud.apigw.ntruss.com` | `ncloud.apigw.gov-ntruss.com` | `fin-ncloud.apigw.fin-ntruss.com` |
| `billing` | `billingapi.apigw.ntruss.com/billing/v1` | `billingapi.apigw.gov-ntruss.com/billing/v1` | `billingapi.apigw-pub.fin-ntruss.com/billing/v1` |
| `subaccount` | `subaccount.apigw.ntruss.com/api/v1` | `subaccount.apigw.gov-ntruss.com/api/v2`(Sub Account API v2) | - |
| `sts` | `sts.apigw.ntruss.com/api/v1` | `sts.apigw.gov-ntruss.com/api/v1` | `sts.apigw.fin-ntruss.com/api/v1` |
| `vnks` | `nks.apigw.ntruss.com/vnks/v2` | - | - |
| `vses` / `vses2` | `vpcsearchengine.apigw.ntruss.com/api/v1`, `/api/v2` | - | - |
| `vcdss` | `clouddatastreamingservice.apigw.ntruss.com/api/v1` | - | - |
| `sourcecommit`, `sourcebuild`, `sourcepipeline` | `<service>.apigw.ntruss.com/api/v1` | - | - |
| `vsourcedeploy`, `vsourcepipeline` | `vpcsourcedeploy.apigw.ntruss.com/api/v1`, `vpcsourcepipeline.apigw.ntruss.com/api/v1` | - | - |

존별 공용 게이트웨이 서비스:

- `pub`: autoscaling, cdn, clouddb, loadbalancer, server, vautoscaling, vcache, vhadoop, vloadbalancer, vmongodb, vmssql,
  vmysql, vnas, vpc, vpostgresql, vredis, vserver
- `gov`: server, vautoscaling, vcache, vloadbalancer, vmongodb, vmssql, vmysql, vnas, vpc, vpostgresql, vredis, vserver
- `fin`: vautoscaling, vcache, vloadbalancer, vmongodb, vmssql, vmysql, vnas, vpc, vpostgresql, vredis, vserver

## 목록에 없는 서비스

API 주소가 문서로 확인된 서비스만 넣었습니다(NAVER Cloud API 가이드, 공식 SDK, 공공 Classic `server`는 실제 호출 확인).
나머지는 거절해서, 서비스 이름을 잘못 적어도 모르는 호스트로 서명된 요청이 나가지 않게 합니다.
위 표의 원본은 `src/ncp_mcp/endpoints.py`입니다.

`NCP_MCP_EXTRA_SERVICES="zone:service,..."`(예: `"gov:cdn"`)는 **공용 게이트웨이 서비스만** 추가합니다.
`https://<존 게이트웨이>/<service>/v2/<action>`으로 같은 서명 방식으로 호출합니다. 호스트·경로·서명 방식이 다른 서비스는
추가할 수 없습니다. 예를 들어 Object Storage는 자체 호스트의 S3 호환 API라서 이 방법으로 쓸 수 없습니다.
추가한 서비스에도 읽기 전용·쓰기 규칙은 똑같이 적용됩니다. 와일드카드(`gov:*`)는 지원하지 않으며, 읽을 수 없는 항목은
`ncp_profiles`의 `config_warnings`에 나옵니다.

## API 가이드 명세

`ncp_search_docs`와 `ncp_get_doc`은 패키지에 들어 있는 `src/ncp_mcp/data/ncp_docs.json`을 읽습니다. 이 서버가 호출할 수 있는
서비스에 대해 세 존의 동작별 메서드·경로·파라미터(이름·타입·필수 여부·허용 값·기본값)를 네이버클라우드 API 가이드에서
가져온 것입니다. 설명 문장은 없고, 답마다 가이드 페이지 링크를 붙입니다. 도구는 네트워크를 쓰지 않습니다.
갱신 방법은 [CONTRIBUTING.md](../CONTRIBUTING.md)(영어)를 보세요.
