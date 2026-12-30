# 도구

**한국어** | [English](tools.md) · [README](../README.ko.md)

| 도구 | 설명 |
|---|---|
| `ncp_profiles` | 사용 가능한 프로필·존, 규칙에 어긋나 꺼진 프로필과 이유, 쓰기 허용 여부, 읽은 자격증명 파일, 읽지 못한 설정 항목. `verify=true`면 키 주인(계정 ID·로그인 별칭·메인/서브) 확인 (비밀값은 반환하지 않음) |
| `ncp_search_docs` | 패키지에 들어 있는 API 가이드 명세에서 동작을 이름이나 단어(한국어·영어)로 찾기. 오프라인, 인증 정보 불필요 |
| `ncp_get_doc` | 동작의 HTTP 메서드, 파라미터(타입·필수 여부·허용 값·기본값), 가이드 페이지, `ncp_read`/`ncp_write` 중 무엇으로 실행하는지 표시. 오프라인, 인증 정보 불필요 |
| `ncp_read` | **조회 전용** API 호출 1~50건(동시 5건). 서명, `responseFormatType=json`, 목록 파라미터 펼치기, 페이지 자동 넘김, `fields`로 필요한 필드만 반환. 항목별 실패는 다른 항목에 영향 없음 |
| `ncp_write` | 생성·변경·삭제 API 호출. **`NCP_ALLOW_WRITE=true`로 실행했을 때만 등록됨** |

## 예시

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

## 재시도, 페이지 넘김, 크기 제한

- 조회 요청은 429·5xx·시간 초과 때 최대 2번 다시 시도하고(`NCP_MCP_RETRIES`), 동시 요청은 5개로 제한합니다(`NCP_MCP_CONCURRENCY`).
- 결과 하나는 JSON 기준 10만 자(약 2만 5천 토큰)를 넘지 않습니다(`NCP_MCP_MAX_RESULT_CHARS`). 넘으면 목록 앞부분만 남기고
  `truncated`에 이유를 적습니다. `ncp_read`에 여러 건을 넣으면 이 한도를 호출 수로 나눠 씁니다. 잘렸다면 `fields`로 필요한 필드만 받거나 조건을 좁히세요.
