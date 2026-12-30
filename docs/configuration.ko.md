# 설정

**한국어** | [English](configuration.md) · [README](../README.ko.md)

## 서버 등록

**Claude Code**: 명령 한 줄로 등록합니다.

```sh
claude mcp add ncloud --scope user -- uvx ncloud-mcp-server@0.9.4
```

`--scope`로 등록 위치를 고릅니다.
- `local`(기본값): 현재 프로젝트에서 나만 사용 (`~/.claude.json`에 저장)
- `user`: 모든 프로젝트에서 나만 사용
- `project`: 프로젝트 루트의 `.mcp.json`에 저장해 팀과 공유

등록 확인은 `claude mcp list`, 삭제는 `claude mcp remove ncloud`.

**다른 MCP 클라이언트**: 설정 파일에 직접 추가합니다.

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

## 설정 항목

설정은 모두 서버 프로세스의 환경변수로 합니다.

| 변수 | 기본값 | 설명 |
|---|---|---|
| `NCP_ALLOW_WRITE` | 꺼짐 | `true`(또는 `1`, `yes`)면 `ncp_write`를 등록 |
| `NCP_WRITE_ALLOWLIST` | 비어 있음 | 쉼표로 구분한 변경 허용 항목 `[METHOD ]service:action`([안전장치](safety.ko.md) 참고). 와일드카드 없음 |
| `NCP_MCP_EXTRA_SERVICES` | 비어 있음 | 목록에 없는 공용 게이트웨이 서비스를 쉼표로 구분한 `zone:service`로 추가([목록에 없는 서비스](services.ko.md#목록에-없는-서비스) 참고). 존·서비스는 대소문자와 앞뒤 공백을 가리지 않음. 와일드카드 없음 |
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
