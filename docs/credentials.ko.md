# 자격증명

**한국어** | [English](credentials.md) · [README](../README.ko.md)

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
