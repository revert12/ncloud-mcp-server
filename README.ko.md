# ncloud-mcp-server

**한국어** | [English](README.md)

AI 어시스턴트가 NAVER Cloud Platform(Ncloud) 리소스를 조회하게 해 줍니다. 변경은 직접 허용했을 때만 합니다.
*A lightweight MCP server for NAVER Cloud Platform: a few generic tools instead of one tool per API.*

API마다 도구를 하나씩 만들지 않고 서명된 범용 도구 몇 개로 모든 Ncloud API를 부릅니다. 그래서 연결해도 대화
컨텍스트를 거의 차지하지 않습니다. 민간(`pub`)·공공(`gov`)·금융(`fin`) 존을 지원합니다.

> 네이버클라우드 공식 프로젝트가 아닙니다.

## 빠른 시작

**1. [uv](https://docs.astral.sh/uv/)를 설치합니다** (Python 3.10 이상).

**2. Ncloud CLI가 쓰는 파일 `~/.ncloud/configure`에 키를 적습니다.**

```ini
[mycompany-pub]
ncloud_access_key_id = <access key>
ncloud_secret_access_key = <secret key>
ncloud_zone = pub
```

프로필 이름은 존으로 끝나야 합니다(`-pub`, `-gov`, `-fin`). 조회 권한만 준 서브계정 키를 권장합니다.
여러 프로필, 환경변수, 규칙은 [자격증명](docs/credentials.ko.md)을 보세요.

**3. 서버를 등록합니다.** Claude Code:

```sh
claude mcp add ncloud --scope user -- uvx ncloud-mcp-server@0.9.4
```

다른 MCP 클라이언트(`.mcp.json` 또는 클라이언트 설정 파일):

```json
{
  "mcpServers": {
    "ncloud": { "command": "uvx", "args": ["ncloud-mcp-server@0.9.4"] }
  }
}
```

**4. 물어봅니다.** 예를 들면:

- "내 키는 어느 NCP 계정, 어느 사용자 것이야?"
- "KR 리전 서버 목록을 상태랑 사설 IP까지 보여줘."
- "KR에 있는 VPC와 서브넷을 알려줘."

처음 설치한 상태에서는 조회만 합니다. [변경을 켜기](#리소스-변경하기) 전에는 리소스를 바꿀 수 있는 도구가 아예 없습니다.

## 도구

| 도구 | 하는 일 |
|---|---|
| `ncp_profiles` | 사용 가능한 프로필·존, 꺼진 프로필과 이유, 설정 문제. `verify=true`면 키 주인 확인 |
| `ncp_search_docs` | 패키지에 든 API 가이드 명세에서 동작을 이름이나 단어(한국어·영어)로 찾기. 오프라인 |
| `ncp_get_doc` | 동작의 메서드, 파라미터, 가이드 페이지. 오프라인 |
| `ncp_read` | 조회 전용 호출 1~50건을 한 번에. 서명, 페이지 자동 넘김, `fields`로 필요한 필드만 |
| `ncp_write` | 생성·변경·삭제. 변경을 켰을 때만 생김 |

```jsonc
// 서버 목록 (필요한 필드만)
ncp_read(calls=[{"service": "vserver", "action": "getServerInstanceList", "params": {"regionCode": "KR"},
                 "fields": ["serverName", "serverInstanceStatus.code", "privateIp"]}])

// 어떤 동작인지 모를 때: 찾고, 파라미터를 보기
ncp_search_docs(query="load balancer listener", service="vloadbalancer")
ncp_get_doc(service="vserver", action="getServerInstanceList")
```

예시와 결과 필드는 [도구](docs/tools.ko.md)를 보세요.

## 기본은 안전하게

- `ncp_read`는 HTTP 메서드가 아니라 동작 이름으로 **조회라고 확인된 것**(`getServerInstanceList`)만 실행합니다.
  Ncloud 공용 게이트웨이는 삭제도 GET으로 받기 때문입니다.
- 비밀값을 돌려주는 조회(root 비밀번호, `kubeconfig`)는 `ncp_read`에서 막습니다.
- 문서로 확인된 서비스만 부르고, 서명된 요청은 선택한 존의 API 게이트웨이로만 보냅니다.
- 변경에는 두 단계가 필요합니다: `NCP_ALLOW_WRITE=true`, 그리고 `NCP_WRITE_ALLOWLIST`에 동작을 하나씩 적기.
  변경 요청은 재시도하지 않고, 감사 기록을 켜면 모든 시도를 남깁니다.
- 키는 결과나 오류 메시지에 나오지 않습니다.

MCP 클라이언트에서는 `ncp_read`는 허용, `ncp_write`는 매번 확인으로 두세요
(Claude Code: `permissions.allow`에 `mcp__ncloud__ncp_read`, `permissions.ask`에 `mcp__ncloud__ncp_write`).
자세한 규칙은 [안전장치](docs/safety.ko.md)를 보세요.

## 리소스 변경하기

서버를 `NCP_ALLOW_WRITE=true`로 실행하고, 부를 동작을 쉼표로 구분해 하나씩 적습니다.
공용 게이트웨이 동작은 `service:action`, REST 형식은 메서드를 앞에 적습니다. 와일드카드는 없습니다.

```sh
claude mcp add ncloud --scope user \
  -e NCP_ALLOW_WRITE=true \
  -e NCP_WRITE_ALLOWLIST="vserver:stopServerInstances,vserver:startServerInstances" \
  -e NCP_MCP_AUDIT_LOG="$HOME/ncloud-mcp-audit.jsonl" \
  -- uvx ncloud-mcp-server@0.9.4
```

모든 설정과 감사 기록 형식은 [설정](docs/configuration.ko.md)을 보세요.

## 더 보기

- [도구](docs/tools.ko.md): 예시, 결과, 페이지 넘김과 크기 제한
- [안전장치](docs/safety.ko.md): 조회와 변경을 가르는 방법, 변경 허용 목록
- [자격증명](docs/credentials.ko.md): 프로필, 존, 환경변수
- [설정](docs/configuration.ko.md): 모든 설정, 쓰기 감사 기록
- [서비스](docs/services.ko.md): 존별 주소, 서비스 추가, API 가이드 명세

## 개발

```sh
uv sync
uv run pytest
```

[CONTRIBUTING.md](CONTRIBUTING.md)(영어)를 보세요.

## 라이선스

MIT
