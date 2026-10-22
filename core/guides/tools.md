# 도구 등록(tools.json)과 제한 값(limits.md) 작성 가이드

출처: REA `src/contracts/toolEffects.ts`, `src/application/CapabilityInventory.ts`, `src/application/binary/AnalysisSnapshotCache.ts`, `src/config/mcpResponseBudget.ts`, `src/config/mcpInputSchemaProfile.ts`, `docs/tool-design.md`.

## 도구 등록

도구를 처음 쓰기 전에 `.harness/tools.json`의 `tools`에 등록한다. 도구 이름은 플랫폼마다 다르다.

| 플랫폼 | 등록할 이름 | 이름 비교 |
| --- | --- | --- |
| Claude Code | `Read`, `Bash`, MCP 도구는 `mcp__<서버>__<도구>` | 정확히 같아야 한다 |
| opencode 1.x | `read`, `bash`, MCP 도구는 `<서버>_<도구>` | 대소문자, `-`, `_`, 공백을 무시한다. omO가 hook에 `Bash`, `TaskHarnessHarnessStatus`처럼 바꾼 이름을 넘기기 때문이다 |

**등록하지 않은 도구는 PreToolUse hook이 거부한다.** 하네스 MCP 도구, `.harness/` 파일 읽기, `.harness/` 양식 편집은 등록 없이 쓸 수 있다.

`.harness/tool-presets.json`에 그 플랫폼 기본 도구의 예시가 있다(Claude Code: Read, Grep, Glob, Edit, Write, Bash, WebFetch, WebSearch / opencode: read, grep, glob, list, edit, write, bash, webfetch, task). 이번 작업에서 쓸 것만 복사하고, 이번 작업에서 실제로 하는 일에 맞게 값을 다시 판단한다. 예를 들어 셸로 테스트만 돌린다는 것을 확신하면 `affectsSharedState`를 false로 바꿀 수 있지만, 확신이 없으면 `"unknown"`으로 둔다.

### 이 하네스에서 추가된 필드

| 필드 | 뜻 |
| --- | --- |
| `evidence_authority` | hook이 이 도구의 결과를 근거로 기록할 때 붙이는 출처 등급. charter.md 7절 대응표와 맞춘다 |
| `enumerates` | 검색·목록 도구면 true. 근거의 조사 범위가 unknown으로 기록된다 |
| `requires_executables` | PATH에 있어야 하는 실행 파일. 없으면 hook이 호출을 거부하고 `capabilities`에 이유가 나온다 |
| `requires_env` | 설정되어 있어야 하는 환경 변수 |

`capabilities` 도구는 호출할 때마다 실행 파일과 환경 변수를 다시 확인해서, 같은 상태의 도구끼리 묶어 보여준다. 환경이 바뀌었으면 다시 호출한다.

### 효과 플래그

각 플래그를 `true` / `false` / `"unknown"`으로 적는다. 판단 기준은 "이 도구가 지원하는 입력 중 하나라도 그 효과를 낼 수 있는가"다. 이번 호출에서만 안 그런다고 false로 적지 않는다.

| 플래그 | true인 예 |
| --- | --- |
| `mutatesTarget` | 소스 파일 편집, DB 행 수정 |
| `mutatesSession` | 근거 기록, 열린 세션의 현재 위치 변경 |
| `writesFilesystem` | 임시 파일 생성, 출력 파일 저장 |
| `launchesProcess` | 셸 명령, 테스트 러너 실행 |
| `accessesNetwork` | HTTP 요청, 패키지 설치 |
| `changesUiState` | 브라우저 클릭, 창 열기 |
| `mayDiscardData` | `rm`, 덮어쓰기, `git reset --hard`, 테이블 삭제 |
| `executesForeignCode` | 작업 대상 프로그램 실행, 내려받은 스크립트 실행, 사용자가 고른 실행 파일 실행 |
| `affectsSharedState` | 메시지·메일 전송, `git push`, PR·이슈 댓글, 결제, 공유 문서 수정 |
| `idempotent` | 같은 입력으로 다시 실행해도 결과와 부작용이 같다 |

셸처럼 무엇이든 할 수 있는 도구는 대부분 `"unknown"`이나 true가 된다. `"unknown"`이 하나라도 있으면 그 도구는 파괴적인 도구로 취급되어, 검사 결과의 `tools_requiring_user_approval`에 나온다.

### 파생 표시 (직접 쓰지 않음)

- 읽기 전용 = 어떤 효과도 없음
- 파괴적 = `mayDiscardData` 또는 `executesForeignCode` 또는 `affectsSharedState` 또는 destructive로 표시한 domain_effects, 또는 unknown 효과가 있음
- 사용자 승인 필요 = 파괴적

REA처럼 이 판단은 플래그에서만 계산된다. 도구 이름에 "read"가 들어 있다고 읽기 전용으로 보지 않는다.
파괴적인 도구를 호출하면 PreToolUse hook이 사용자 승인을 요구한다(`ask`). opencode에서는 omO가 승인 창을 띄우지 못하므로 같은 경우를 거부한다. 운영자가 `TASK_HARNESS_DESTRUCTIVE=allow`(opencode는 설치 옵션 `--destructive allow`)로 미리 승인한 환경에서는 승인 없이 진행되지만, 그때도 실제로 삭제·전송·push를 하기 전에는 그 행동을 사용자에게 알린다.

쓰기 효과가 있는 도구(읽기 전용이 아닌 도구)의 인자에 `.harness/evidence.jsonl` 같은 하네스 기록 파일 경로가 들어 있으면, 등록된 도구라도 hook이 거부한다.

### domain_effects

작업 영역에만 있는 효과를 추가한다. 예: 모바일 기기를 다루는 작업이면 `{"mutatesDevice": {"value": true, "destructive": true, "meaning": "연결된 기기의 앱이나 파일을 바꿈"}}`.

### returns_external_content

결과(성공과 실패 모두)에 외부에서 온 텍스트가 들어갈 수 있으면 true다. 기본값은 true다. 하네스 자신이 만든 값만 돌려준다고 확인한 도구만 false로 바꾼다. 셸, 파일 읽기, 웹 요청은 항상 true다. 에러 메시지에도 외부 텍스트가 섞일 수 있다.

### availability

| 필드 | 쓰는 법 |
| --- | --- |
| `available` | 지금 쓸 수 있으면 true. 확인 전이면 "unknown" |
| `reason` | false나 unknown이면 이유. 예: "pytest가 PATH에 없음" |
| `remediation` | 쓸 수 있게 하는 방법. 예: "python -m pytest 로 실행". 모르면 null |
| `client_requirements` | 이 도구가 요구하는 클라이언트 기능 |

도구 목록에 있다고 지금 쓸 수 있다는 뜻은 아니다. 환경이 바뀌면 다시 확인한다.

### cache

`cacheable: true`는 "같은 입력이면 이전 근거를 재사용해도 된다"는 뜻이다. 다음 조건을 모두 만족할 때만 true다.

- `stateful`이 false다. 현재 시각, 현재 커서, 현재 열린 문서처럼 상태에 따라 결과가 바뀌는 도구는 stateful이다.
- `mutatesTarget`, `writesFilesystem`, `mayDiscardData`, `executesForeignCode`, `affectsSharedState`가 모두 false다.

조건을 어기면 `uncacheable_tool_marked_cacheable` 오류다. 캐시해도 되는 도구라도 잘린 결과는 재사용하지 않고, 재사용했다면 결론 장부에 그 사실을 적는다.

## 제한 값 (limits.md)

### 1절 제한 값과 근거

제한(최대 행 수, 응답 크기, 동시 실행 수, 재시도 횟수)을 둘 때는 근거를 다음 중 하나로 적는다.

| 근거 형식 | 예 |
| --- | --- |
| `measured:ev_...` | 1만 행 처리 때 메모리가 3.8 GiB였다는 측정 근거 |
| `format:` | `format: CSV 셀 하나는 32,767자 제한 (대상 스프레드시트 형식)` |
| `protocol:` | `protocol: API가 페이지당 최대 100건만 돌려줌` |
| `authority:` | `authority: 사용자가 운영 DB에는 읽기만 허용함` |

"에이전트가 많이 못 읽을 것 같아서" 같은 가정은 근거가 아니다(`unjustified_limit`). REA가 13 KiB 스키마 예산을 실제 클라이언트 거부 측정으로 정한 것처럼, 값은 측정하거나 실제 제약에서 가져온다.

"잘못된 값이 들어오면" 칸에는 거부할지 적는다. 잘못된 설정을 조용히 기본값으로 바꾸면, 사용자는 자기 설정이 적용되지 않은 줄 모르게 된다.

### 2절 기한 소유자

시간 제한을 누가 가지고 있는지 적는다.

| 기한 | 소유자 | 늘려도 바뀌지 않는 것 |
| --- | --- | --- |
| 도구 호출 대기 시간 | 클라이언트 | 도구 내부의 작업 제한 시간 |
| 테스트 하나의 제한 시간 | 테스트 러너 설정 | 클라이언트 대기 시간 |
| 외부 API 요청 제한 시간 | HTTP 클라이언트 | 외부 서버의 처리 시간 |

시간 초과가 나면 어느 기한이 끝났는지 먼저 구분한다. 클라이언트 대기 시간만 늘리는 것으로는 도구 쪽 제한 시간 초과가 해결되지 않는다.
