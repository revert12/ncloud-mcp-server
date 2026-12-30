# 안전장치

**한국어** | [English](safety.md) · [README](../README.ko.md)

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
  [목록에 없는 서비스](services.ko.md#목록에-없는-서비스) 참고).
- 도구마다 MCP 표준 표시(`readOnlyHint`/`destructiveHint`)를 붙였습니다. 클라이언트 권한 설정에서
  **`ncp_read`는 허용, `ncp_write`는 매번 확인**으로 나눠 두는 것을 권장합니다.
  (Claude Code 예: `permissions.allow`에 `mcp__ncloud__ncp_read`, `permissions.ask`에 `mcp__ncloud__ncp_write`)
- 서명된 요청은 선택한 존의 API 게이트웨이 도메인(`*.apigw.ntruss.com` 등)으로만 보냅니다.
- 키는 오류 메시지와 결과에 포함하지 않습니다. 최종 권한 경계는 Access Key의 서브계정 권한이므로 **조회 권한만 준 서브계정 키** 사용을 권장합니다.
- `ncp_write` 호출은 감사 기록으로 남길 수 있습니다: [쓰기 감사 기록](configuration.ko.md#쓰기-감사-기록).
