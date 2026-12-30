# ncloud-mcp-server

**한국어** | [English](README.md)

NAVER Cloud Platform(Ncloud)용 가벼운 MCP 서버입니다.
*A lightweight MCP server for NAVER Cloud Platform: a few generic tools instead of one tool per API.*

API마다 도구를 하나씩 만들지 않고, **서명된 범용 호출 도구 몇 개**로 모든 Ncloud API를 부릅니다.
도구 정의가 작아서 MCP 연결만으로 대화 컨텍스트를 거의 차지하지 않습니다.

> 네이버클라우드 공식 프로젝트가 아닙니다.

## 도구

| 도구 | 설명 |
|---|---|
| `ncp_profiles` | 사용 가능한 프로필·존, 규칙에 어긋나 꺼진 프로필과 이유, 쓰기 허용 여부, 읽은 자격증명 파일, 읽지 못한 설정 항목. `verify=true`면 키 주인(계정 ID·로그인 별칭·메인/서브) 확인 (비밀값은 반환하지 않음) |
| `ncp_search_docs` | 패키지에 들어 있는 API 가이드 명세에서 동작을 이름이나 단어(한국어·영어)로 찾기. 오프라인, 인증 정보 불필요 |
| `ncp_get_doc` | 동작의 HTTP 메서드, 파라미터(타입·필수 여부·허용 값·기본값), 가이드 페이지, `ncp_read`/`ncp_write` 중 무엇으로 실행하는지 표시. 오프라인, 인증 정보 불필요 |
| `ncp_read` | **조회 전용** API 호출 1~50건(동시 5건). 서명, `responseFormatType=json`, 목록 파라미터 펼치기, 페이지 자동 넘김, `fields`로 필요한 필드만 반환. 항목별 실패는 다른 항목에 영향 없음 |
| `ncp_write` | 생성·변경·삭제 API 호출. **`NCP_ALLOW_WRITE=true`로 실행했을 때만 등록됨** |

```jsonc
// 어떤 동작인지 모를 때: 찾고, 파라미터를 보고, 호출
ncp_search_docs(query="load balancer listener", service="vloadbalancer")
ncp_get_doc(service="vserver", action="getServerInstanceList")

// 서버 목록 (필요한 필드만)
ncp_read(calls=[{"service": "vserver", "action": "getServerInstanceList", "params": {"regionCode": "KR"},
                 "fields": ["serverName", "serverInstanceStatus.code", "privateIp"]}])

// 같은 필드를 표로: 목록이 {"columns": [...], "rows": [["web-1", "RUN", "10.0.0.5"], ...]}로 바뀜
ncp_read(calls=[{"service": "vserver", "action": "getServerInstanceList",
                 "fields": ["serverName", "serverInstanceStatus.code", "privateIp"], "table": true}])

// 서브계정 목록 (REST 형식 서비스)
ncp_read(calls=[{"service": "subaccount", "action": "/sub-accounts"}])

// 여러 리전 한 번에
ncp_read(calls=[
  {"service": "vserver", "action": "getServerInstanceList", "params": {"regionCode": "KR"}},
  {"service": "vserver", "action": "getServerInstanceList", "params": {"regionCode": "JPN"}}
])
```

## 안전장치

- **조회와 변경을 도구 단위로 나눴습니다.** `ncp_read`는 `get*`·`list*`·`describe*` 같은 조회 동작과
  REST 형식의 GET만 허용합니다. Ncloud의 공용 게이트웨이 API는 삭제 동작도 GET으로 받기 때문에
  HTTP 메서드가 아니라 **동작 이름**으로 판정합니다.
- 판정 기준은 **"조회라고 확인된 것만 허용"**입니다. 공용 게이트웨이 서비스에서는 동작이 경로 한 단계짜리이고,
  조회 동사로 시작하는 camelCase(`getServerInstanceList`)일 때만 조회로 봅니다.
  `terminateserverinstances`·`TerminateServerInstances`·`terminateServerInstances/x`처럼 형식이 다르면 변경으로 보고 막습니다.
- REST 형식 서비스에서는 경로 세그먼트 하나라도 NCP 변경 동작이 쓰는 동사(`restart`, `stop`, `delete` 등, API 가이드와
  SDK에서 모은 목록)로 시작하면 GET이라도 변경으로 봅니다. 대소문자와 `-`·`_`는 가리지 않으므로 `restartKafkaService`,
  `restartkafkaservice`, `RESTARTKAFKASERVICE`, `restart-kafka-service`가 모두 막힙니다. 조회 동사로 시작하지 않는
  camelCase 세그먼트도 변경으로 보기 때문에 이름이 camelCase인 리소스(`/repository/myRepo`)는 `ncp_read`에서 거절되며,
  오류 메시지에 어느 세그먼트 때문인지와 `ncp_write`로 부르는 방법이 나옵니다.
- 조회 동작이지만 **비밀값을 돌려주는 동작**(`getRootPassword`, `getRootPasswordServerInstanceList`, NKS `kubeconfig`)은
  `ncp_read`에서 막습니다. `kubeconfig.yaml`, `kube-config`처럼 바꿔 적거나 대소문자를 바꿔도 막힙니다.
  꼭 필요하면 `NCP_WRITE_ALLOWLIST`에 적은 뒤 `ncp_write`로 호출하세요.
- 변경은 `ncp_write`로만 할 수 있고, 이 도구는 서버를 `NCP_ALLOW_WRITE=true`로 실행했을 때만 나타납니다.
  그리고 호출할 동작을 `NCP_WRITE_ALLOWLIST`에 쉼표로 구분해 하나씩 적어야 합니다. 변경 요청은 재시도하지 않습니다.
  - 공용 게이트웨이 서비스는 `vserver:stopServerInstances`처럼 적습니다. 공용 게이트웨이는 GET과 POST를 같은 호출로 받으므로 둘 다 허용됩니다.
  - REST 형식 서비스는 메서드를 앞에 적습니다: `POST subaccount:/sub-accounts`, `DELETE subaccount:/sub-accounts/123`.
    메서드를 생략하면 GET만 허용하고, 같은 경로라도 POST만 허용하면 DELETE는 막힙니다.
  - 0.5.x 이하에서 `subaccount:/sub-accounts`처럼 메서드 없이 적어 POST 등을 쓰고 있었다면 메서드를 붙여 주세요.
  - **와일드카드는 지원하지 않습니다**(`vserver:*`는 아무것도 허용하지 않음). 동작을 하나씩 적으세요. 읽을 수 없는 항목(`:` 없음,
    따옴표, `,` 대신 `;`, 모르는 메서드)은 `ncp_profiles`의 `config_warnings`에 원문과 이유가 나옵니다.
- 호출할 수 있는 서비스는 존별 허용 목록(`src/ncp_mcp/endpoints.py`, NCP 공식 API 문서 기준)으로 제한합니다.
  목록에 없는 서비스는 `NCP_MCP_EXTRA_SERVICES="gov:cdn"`처럼 직접 추가해야 합니다(공용 게이트웨이 서비스만,
  [목록에 없는 서비스](#목록에-없는-서비스) 참고).
- 조회 요청은 429·5xx·시간 초과 때 최대 2번 다시 시도하고(`NCP_MCP_RETRIES`), 동시 요청은 5개로 제한합니다(`NCP_MCP_CONCURRENCY`).
- 결과 하나는 JSON 기준 10만 자(약 2만 5천 토큰)를 넘지 않습니다(`NCP_MCP_MAX_RESULT_CHARS`). 넘으면 목록 앞부분만 남기고
  `truncated`에 이유를 적습니다. `ncp_read`에 여러 건을 넣으면 이 한도를 호출 수로 나눠 씁니다. 잘렸다면 `fields`로 필요한 필드만 받거나 조건을 좁히세요.
- 도구마다 MCP 표준 표시(`readOnlyHint`/`destructiveHint`)를 붙였습니다. 클라이언트 권한 설정에서
  **`ncp_read`는 허용, `ncp_write`는 매번 확인**으로 나눠 두는 것을 권장합니다.
  (Claude Code 예: `permissions.allow`에 `mcp__ncloud__ncp_read`, `permissions.ask`에 `mcp__ncloud__ncp_write`)
- 서명된 요청은 선택한 존의 API 게이트웨이 도메인(`*.apigw.ntruss.com` 등)으로만 보냅니다.
- 키는 오류 메시지와 결과에 포함하지 않습니다. 최종 권한 경계는 Access Key의 서브계정 권한이므로 **조회 권한만 준 서브계정 키** 사용을 권장합니다.

## 설치

Python 3.10 이상, [uv](https://docs.astral.sh/uv/) 필요.

**Claude Code** — 명령 한 줄로 등록합니다.

```sh
claude mcp add ncloud --scope user -- uvx ncloud-mcp-server@0.9.4
```

`--scope`로 등록 위치를 고릅니다.
- `local`(기본값): 현재 프로젝트에서 나만 사용 (`~/.claude.json`에 저장)
- `user`: 모든 프로젝트에서 나만 사용
- `project`: 프로젝트 루트의 `.mcp.json`에 저장해 팀과 공유

등록 확인은 `claude mcp list`, 삭제는 `claude mcp remove ncloud`.

**다른 MCP 클라이언트** — 설정 파일에 직접 추가합니다.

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

버전을 고정(`@0.9.4`)해 쓰는 것을 권장합니다. 패키지는 [PyPI](https://pypi.org/project/ncloud-mcp-server/)에 올라 있습니다.

## 자격증명

Ncloud CLI와 같은 파일 `~/.ncloud/configure`(INI)를 읽습니다. 섹션 하나가 프로필 하나입니다.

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

**프로필 규칙**(어긴 프로필은 사용하지 않고 `ncp_profiles`의 `disabled`에 이유를 보여 줍니다)
- `ncloud_zone`(`pub` · `gov` · `fin`)을 반드시 적습니다.
- 프로필 이름은 소문자·숫자·하이픈이고 **끝이 존과 같아야** 합니다(`-pub`, `-gov`, `-fin`). 이름만 봐도 존을 알 수 있게 하기 위해서입니다. 그래서 `[DEFAULT]`는 쓸 수 없습니다.
- 프로필이 2개 이상이면 호출할 때마다 `profile`을 지정해야 합니다. 기본 프로필은 없습니다.
- 사용 가능한 프로필 이름은 서버 시작 시 도구 정의에 선택 목록으로 들어갑니다. 프로필을 바꾸면 MCP 서버를 다시 시작하세요.
- `ncp_profiles(verify=true)`는 각 키가 실제로 어느 NCP 계정·사용자의 키인지 STS(`caller-identity`)로 확인해 보여 줍니다. 세 존 모두 쓸 수 있습니다.

Ncloud CLI는 `--profile <이름>`으로 같은 프로필을 쓸 수 있습니다.

- 환경변수 `NCLOUD_ACCESS_KEY`·`NCLOUD_SECRET_KEY`·`NCLOUD_ZONE`을 주면 `env-<zone>` 프로필이 추가됩니다.
  파일에 같은 이름의 프로필이 있으면 환경변수 쪽을 쓰고, `config_warnings`에 그 사실을 알립니다.
- `NCP_MCP_CONFIG`로 설정 파일 위치를 바꿀 수 있습니다. `ncp_profiles`의 `source`에 실제로 읽은 파일이 나옵니다.
  `NCP_MCP_CONFIG`로 지정한 파일이 없거나 디렉터리이거나 INI 형식이 깨졌으면(줄 번호와 섹션 이름만 알리고 줄 내용은 보여 주지
  않음) `disabled`에 이유가 나옵니다.
- 키 값에 비ASCII 문자·공백·따옴표·제어 문자가 있으면(대개 복사·붙여넣기 실수) 그 프로필을 쓰지 않습니다. 이유에는 어느 키인지만
  나오고 값은 나오지 않습니다.

## 설정

설정은 모두 서버 프로세스의 환경변수로 합니다.

| 변수 | 기본값 | 설명 |
|---|---|---|
| `NCP_ALLOW_WRITE` | 꺼짐 | `true`(또는 `1`, `yes`)면 `ncp_write`를 등록 |
| `NCP_WRITE_ALLOWLIST` | 비어 있음 | 쉼표로 구분한 변경 허용 항목 `[METHOD ]service:action`([안전장치](#안전장치) 참고). 와일드카드 없음 |
| `NCP_MCP_EXTRA_SERVICES` | 비어 있음 | 목록에 없는 공용 게이트웨이 서비스를 쉼표로 구분한 `zone:service`로 추가([아래](#목록에-없는-서비스) 참고). 존·서비스는 대소문자와 앞뒤 공백을 가리지 않음. 와일드카드 없음 |
| `NCP_MCP_CONFIG` | `~/.ncloud/configure` | 자격증명 파일 |
| `NCLOUD_ACCESS_KEY`, `NCLOUD_SECRET_KEY`, `NCLOUD_ZONE` | 없음 | `env-<zone>` 프로필 추가 |
| `NCP_MCP_AUDIT_LOG` | 꺼짐 | `ncp_write` 호출마다 JSON 한 줄을 덧붙일 파일([쓰기 감사 기록](#쓰기-감사-기록) 참고) |
| `NCP_MCP_TIMEOUT` | `30` | 요청 하나의 제한 시간(초, 5~120) |
| `NCP_MCP_RETRIES` | `2` | 조회 요청이 429·5xx·시간 초과·네트워크 오류일 때 추가 시도 횟수(0~5). 변경 요청은 재시도하지 않음 |
| `NCP_MCP_CONCURRENCY` | `5` | 서버 프로세스 하나의 동시 요청 수, 자동 페이지 이어받기 포함(1~20) |
| `NCP_MCP_MAX_RESULT_CHARS` | `100000` | 결과 하나의 상한, JSON 글자 수(10,000~2,000,000) |

`NCP_WRITE_ALLOWLIST`와 `NCP_MCP_EXTRA_SERVICES`에서 읽을 수 없는 항목은 조용히 버리지 않고 `ncp_profiles`의
`config_warnings`에 보여 줍니다.

Claude Code에서는 서버 이름 뒤, `--` 앞에 `-e 이름=값`으로 줍니다.

```sh
claude mcp add ncloud --scope user \
  -e NCP_ALLOW_WRITE=true \
  -e NCP_WRITE_ALLOWLIST="vserver:stopServerInstances,vserver:startServerInstances" \
  -e NCP_MCP_AUDIT_LOG="$HOME/ncloud-mcp-audit.jsonl" \
  -- uvx ncloud-mcp-server@0.9.4
```

다른 클라이언트는 서버 항목에 `"env"`를 넣습니다.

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

변수를 바꾸면 MCP 서버를 다시 시작하세요.

## 쓰기 감사 기록

`NCP_MCP_AUDIT_LOG=<파일>`을 주면 `ncp_write`를 호출할 때마다 그 파일에 JSON 한 줄을 덧붙입니다(기본은 꺼짐).

```json
{"time": "2026-12-06T01:02:03.456Z", "profile": "mycompany-pub", "zone": "pub", "method": "GET",
 "target": "ncloud.apigw.ntruss.com/vserver/v2/stopServerInstances",
 "param_keys": ["regionCode", "serverInstanceNoList"], "body_keys": [],
 "status": 200, "request_id": "8b1f...", "result": "ok"}
```

- **파라미터와 바디는 키 이름만 남기고 값은 절대 남기지 않습니다.** 바디에 비밀번호나 초기화 스크립트가 들어갈 수 있기
  때문입니다. `request_id`는 응답에 NCP `requestId`가 있으면 그 값입니다.
- `result`는 `ok`(상태 코드 400 미만), `error`(400 이상, 또는 요청을 보내기 전의 네트워크 오류), `unknown`(NCP가 적용했을 수
  있으니 리소스 상태를 확인: 시간 초과나 보낸 뒤 연결이 끊김, 게이트웨이의 HTTP 502·504, 내부 오류, 요청 중 호출 취소),
  `rejected`(보내기 전에 거절, 예: `NCP_WRITE_ALLOWLIST`에 없음) 중 하나입니다. 에이전트가 바꾸려 한 것을 모두 남기기 위해
  거절된 호출도 기록합니다.
- `target`은 요청 주소가 만들어진 뒤에는 `host/path`이고, 거절된 호출은 요청한 `service:action`(`vserver:stopServerInstances`)입니다.
- HTTP 502·504를 받은 변경은 결과에 `warning`이 붙습니다. 적용됐을 수 있다는 뜻입니다.
- 기록을 쓰지 못해도 변경 결과는 그대로이고, 결과에 `audit_warning`이 붙습니다.
- 조회(`ncp_read`)는 기록하지 않습니다. `ncp_write`로 허용한 비밀값 조회는 기록합니다.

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

### 목록에 없는 서비스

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
갱신 방법은 [CONTRIBUTING.md](https://github.com/revert12/ncloud-mcp-server/blob/main/CONTRIBUTING.md)를 보세요.

## 개발

```sh
uv sync
uv run pytest
```

개발 환경, 커밋 전 비밀값 검사, 읽기 전용 판정의 검증 방법은 [CONTRIBUTING.md](CONTRIBUTING.md)(영어)를 보세요.

## 라이선스

MIT
