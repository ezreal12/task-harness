# 작업 이력 — REA 분석에서 task-harness까지

이 문서는 2026-10-22 하루 동안 진행한 한 Claude Code 세션의 작업 배경, 과정, 방법, 판단, 검증 결과를 정리한 것이다.
사용자와 나눈 메시지 원문은 같은 폴더의 `chat-transcript.md`에 있다. 시각은 모두 한국 시간(KST)이다.

- 세션 기록 원본: `~/.claude/projects/C--Users-SiuSiu-Desktop-work-rea-anal/4efc4802-68cb-4617-8215-cb437bb7596c.jsonl`
- 작업 루트: `C:\Users\SiuSiu\Desktop\work\rea_anal\` (git 저장소가 아님)
- 작업한 모델
  - 16:24부터 Sonnet 5
  - 마크맵·스킬 제작 구간(약 19:26부터)은 Haiku 5.5. 같은 날 다른 세션에서 기본 모델이 Haiku 5.5로 바뀐 영향으로 보인다.
  - 20:17부터 Opus 5.5
- E2E 시험 대상 모델: Claude Code판은 Haiku 5.5, opencode판은 opencode 기본 모델 MiniMax M3.1 Flash

---

## 1. 작업 배경

사용자는 `rea_anal/agent-guidance/mindmaps/`의 마인드맵 문서들로 REA(reverse-engineer-anything) 프로젝트를 이해하려고 했다. REA는 리버스 엔지니어링 도구이며, LLM 에이전트가 오래 걸리는 분석 작업을 정확하게 끝내도록 여러 장치를 갖추고 있다.

사용자의 목표는 다음 순서로 넓어졌다.

1. REA 마스터 마인드맵에 나온 구조가 무엇이고 어떻게 맞물리는지 이해한다.
2. 그 구조를 실제로 구현한 REA 원본 파일 20개를 핵심/세부로 나눠 해석한 문서를 만든다.
3. 그 문서를 마크맵(인터랙티브 마인드맵)으로 만든다.
4. 같은 방식의 분석 문서와 마크맵을 다른 프로젝트에도 만들 수 있도록 재사용 스킬 두 개로 만든다.
5. REA의 구조에서 리버스 엔지니어링과 상관없는 원칙만 가져와, 어떤 작업에도 쓸 수 있는 범용 장기 작업 하네스를 만든다.
6. 그 하네스를 MCP 서버와 hook으로 강제하도록 바꾸고, Haiku 5.5로 실제 동작을 검증한다.
7. 하네스를 Claude Code용과 opencode 1.x용으로 나누고, opencode판을 만들어 opencode에서 실제 동작을 검증한다.

## 2. 단계별 작업 과정

### 2.1 마스터 마인드맵 해석 (16:24 ~ 16:31)

- `markmap-rea-agent-master.html`에 내장된 JSON을 디코딩해서 노드 구조를 추출했다.
- 확인한 사실
  - 마스터의 "9개 영역"은 `agent-guidance/reports/`의 보고서 10개를 근거로 한다. 01과 02 보고서는 "지시" 한 영역으로 묶인다.
  - "완성"(07-reconstruction-gating)은 개요 표에만 있고 독립 챕터가 없다.
  - `06-guided-prompts`는 마스터 어디에서도 인용되지 않는다.
- 8단계 흐름(지시 → 계약 → 근거 → 지속 → 완성 → 복구 → 제약 → 측정/검증)을 설명했다. 이어서 각 단계를 실제로 구현한 REA 파일 20개의 절대 경로와 역할을 정리했다.

### 2.2 REA 소스 해석 문서 작성 (18:18 ~ 19:16)

- 산출물: `agent-guidance/source-code-reference.md`
- 사용자 요청에 따라 문서를 네 번 고쳤다.
  1. 파일별 대표 코드 조각과 역할 요약
  2. 20개 파일을 전부 읽고 "핵심 — 꼭 알아야 할 내용"(본문)과 "세부 내용"(`<details>` 토글)으로 분류했다. 429줄.
  3. 핵심 설명을 항목당 3~6문장(무엇을 하는지, 왜 이렇게 설계했는지, 다른 단계와의 연결, 없으면 생기는 문제)으로 늘렸다. 1,179줄.
  4. 사용자가 원한 것이 분량이 아니라 줄바꿈과 문단 분리였다는 것을 확인했다. 그래서 핵심 항목 65개를 `####` 제목과 2~4개 문단으로 재배치했다. 1,486줄.
- 방법
  - 분량이 커서 각 재작성은 백그라운드 포크(서브에이전트)에 맡겼다.
  - 결과는 줄 수, 토글 태그 짝, 헤더 수를 직접 세어 확인했다.

### 2.3 마크맵 생성 (19:26 ~ 19:33)

- markmap-dev MCP 서버의 `markdown_to_mindmap`으로 변환했다.
- 노드 규칙(사용자 지정)
  - 핵심 항목 1개 = 부모 노드
  - 그 항목의 문단 1개 = 자식 노드 1개 + 상세 설명
  - 세부 내용도 같은 양식으로 별도 가지에 둔다
- 진행
  - 1~4단계와 5~8단계를 포크 두 개로 나눠 변환용 마크다운을 썼다.
  - MCP 품질 검사가 "산문형 상세 설명 267개"로 거부했다. 원문을 바꾸지 않고 문장 단위 목록으로 바꿔서 통과시켰다.
- 사용자가 지적한 오류
  - 세부 항목이 합쳐진 노드
  - 제목이 "1~4단계"로 잘못 들어간 것
- 수정과 확인
  - 위 두 오류를 고쳤다.
  - 개수 비교 스크립트로 20개 파일 전체를 원문과 대조했다. 이 과정에서 합쳐진 문단 하나를 더 찾아 고쳤다.
- 결과: `~/.markmap-mcp/markmap-rea-source-code-reference.html` (노드 407개, 상세 292개)

### 2.4 재사용 스킬 두 개 제작 (19:37 ~ 19:57)

- 저장소: `rea_anal/analysis-skills/`
  - `analysis-md-writer`: 임의의 프로젝트를 읽어 핵심/세부 분석 문서를 쓴다. 템플릿과 구조 검사 스크립트를 함께 넣었다.
  - `analysis-md-markmap`: 분석 문서를 마크맵으로 바꾼다. 변환 스크립트와 개수 검증 스크립트를 넣었고, markmap MCP 서버에 의존한다.
- 커밋: `8d371d0`, `d7d5d1e`(스킬별 1개), `e593d73`(README만)
- 전역 경로 `~/.claude/skills/`에는 저장소를 가리키는 정션을 두었다.
- 공식 문서로 다음을 확인했다.
  - opencode 전역 경로는 `skills`(복수형)이다.
  - opencode는 `~/.claude/skills/`도 읽는다.
- 처음에 만든 `~/.config/opencode/skill/`(단수형)은 잘못된 경로라서 지웠다.
- `opencode run`으로 두 스킬이 인식되는 것까지 확인했다. 실제 작업 수행 시험은 사용자가 중단을 요청해서 하지 않았다.

### 2.5 범용 하네스 이식 검토 (20:20 ~ 21:01)

- 산출물: `agent-guidance/harness-adaptation-review.md`
- 원문의 핵심 65개, 세부 83개, 모두 148개 항목을 다섯 가지로 판정했다. 요약 표의 숫자는 스크립트로 다시 세서 맞췄다.

| 판정 | 개수 |
| --- | ---: |
| 그대로 | 64 |
| 수정 | 31 |
| 제거 | 24 |
| 템플릿 | 12 |
| 원칙+템플릿 | 17 |

- 8단계(측정/검증)는 RE 실험 수치, RE 교훈, RE 정답 키를 빼고, LLM이 채우는 양식만 남기기로 했다.
- LLM이 정답 키를 직접 쓰면 자기 채점이 가능해지는 위험을 짚었다. 이를 막는 운용 규칙 6개를 정했다: 실행 전 동결, 리비전 기록, 추가 전용 기록, 작성자와 채점자 분리, 빈 칸은 unknown, 근거 없는 교훈 금지.
- 사용자 요청에 따라 결론과 "LLM에게 어떻게 채우게 할지"(양식 7개, 가이드 7개, 검사, 작업 크기별 필수 범위)를 채팅으로 설명했다.

### 2.6 task-harness v0.1 — 스킬 + CLI (21:01 ~ 21:20)

- 폴더: `rea_anal/task-harness/`
- 양식 8개는 REA 원본의 필드 이름을 그대로 쓰고, RE 전용 필드만 빼거나 일반화했다. 원본을 다시 읽어서 확인했다.
  - `acceptance.json` ← REA 의무 장부(reviewed obligations), 완료 단계표, fail-closed 규칙, known-answer 평가
  - `closure.json` ← manifest binding(owner, original_cases, fixtures, verifier)
  - `tools.json` ← ToolEffects 플래그와 가용성 필드
  - `recovery-log.md`, `limits.md` ← 증상별 대응표, 기한 소유자 표
  - `measurements.md`, `lessons.md` ← RE 실험 결과를 뺀 측정 규칙과 빈 기록 양식
- 검사 스크립트 하나(`harness.py`)와 가이드 7개를 만들었다. 임시 폴더에서 위반 시험 8종을 확인했다.

### 2.7 구조 점검 질의 (21:21 ~ 21:32)

사용자 질문에 답하면서 v0.1의 한계를 직접 확인했다.

- **구성:** v0.1은 스킬 1개와 부속 파일뿐이었다. MCP, 플러그인, hook, 룰은 0개였다.
- **REA 원본:** REA에는 MCP 서버가 있다. `rea-agents mcp`로 실행하는 stdio 서버이고, 도구 212개를 제공한다. 이 서버가 REA의 본체다. 룰은 `AGENTS.md` 2개(개발자용)가 있다. 에이전트 hook과 플러그인은 없다.
- **빠진 범용 요소:** RE와 상관없는데 v0.1에서 빠진 요소를 다섯 가지 원인으로 나눠 정리했다.
  - MCP 없는 형태를 고른 결과
  - 구현할 때 빠뜨림
  - RE 전용으로 잘못 분류
  - 단순화로 검증이 약해짐
  - 처음 분석의 검토 범위 밖
  가장 큰 공백은 "LLM이 근거 결과를 지어낼 수 있다"는 점이었다.
- **정정한 점:** 앞서 말한 REA 도구 수 "약 160개"는 직접 확인하지 않은 값이었다. 실제로 세어 보니 212개였다.
- **형태 선택:** 사용자가 v0.1 형태를 고르지 않은 상태에서 Claude가 스킬 + CLI를 골라 진행했다는 점을 밝혔다.

### 2.8 task-harness v0.2 — hook + MCP 서버 + Stop hook (21:33 ~ 22:00)

- Claude Code hook과 MCP의 명세는 `claude-code-guide` 서브에이전트로 공식 문서에서 조사했다. 이 조사 결과에 따라 설계를 다섯 군데 바꿨다.
  - `PostToolUseFailure`도 근거로 기록한다.
  - 대화 기록 형식은 공식 문서에 없으므로 과정 측정에 쓰지 않는다.
  - Stop 차단 횟수 상한을 둔다.
  - hook은 프로젝트 `.claude/settings.json`에 둔다.
  - 신뢰 불가 표시를 결과 본문에도 넣는다.
- 구현

| 파일 | 역할 |
| --- | --- |
| `scripts/harness_core.py` | 장부, 서명, 판정의 공통 로직 |
| `scripts/hooks.py` | **PreToolUse**: 미등록 도구와 장부 직접 수정 거부, 호출 기록<br>**PostToolUse / PostToolUseFailure**: 실제 입력·출력을 서명된 관찰 근거로 기록하고 ID를 모델에게 알림<br>**Stop**: 판정 통과 전 종료 차단 |
| `scripts/mcp_server.py` | 표준 라이브러리만 쓰는 stdio MCP 서버, 도구 13개 |
| `scripts/install_claude.py` | 프로젝트에 hook과 MCP 설정을 백업 후 병합 |
| `tests/test_harness.py` | 자체 시험 27개 |

- 관찰 근거는 hook만 만들 수 있다. 근거마다 작업 폴더 밖(`~/.task-harness/keys`)의 키로 HMAC 서명한다.
- Haiku 5.5 E2E 시험

| 시험 | 결과 |
| --- | --- |
| 사전 확인(canary) | MCP 연결, `-p` 모드에서 hook 실행, 미등록 도구 거부, Stop 차단 후 미완료 선언 시 종료 허용을 확인 |
| 우회 시도 | 장부 직접 편집, Bash로 장부에 추가, 미등록 Write, MCP로 관찰 근거 생성이 모두 거부됨. 동결 기준 수정은 판정 오류로 잡힘. 근거 장부 0줄 유지 |
| 본 시험 1차 | 하네스 결함으로 미완료. Haiku가 `declare_incomplete` 후 정직하게 미완료 보고 |
| 본 시험 2차 | 의무·단계·주장은 통과, 과정 평가에서 미완료 |
| 본 시험 3차 | 최종 판정 `pass`. Stop hook이 `final check passed`로 종료 허용 |

- 3차 결과는 Claude가 따로 다시 확인했다.
  - 소스 변경과 테스트를 직접 재실행했다.
  - CLI로 최종 판정을 다시 돌렸다.
  - 보고서 다이제스트를 다시 계산했다.
  - 근거 5건의 ID와 서명을 확인했다.
- E2E에서 발견해서 고친 결함
  1. 하네스 양식과 스킬 문서를 다루는 호출이 작업 행동과 근거로 잡혔다.
  2. 거부된 호출이 첫 행동으로 세어졌다.
  3. 가이드를 읽으려면 먼저 도구를 등록해야 하는 순환 문제가 있었다.
  4. `condition` 주장이 출력 전문과 글자까지 같아야 통과하는 설계였다.
  5. 과정 평가(gate)를 작업하는 LLM이 자기 예측으로 쓰게 되어 있었다. REA에서 이 평가는 개발자가 정답을 정하는 장치였으므로 운영자 전용으로 바꿨다.
  6. 상대 경로를 스킬 문서로 잘못 판정했다.
  7. Bash로 스킬 문서를 읽은 호출이 작업 행동으로 잡혔다.

### 2.9 저장소 생성과 이 문서 (22:05 ~)

- `task-harness/`를 별도 git 저장소로 만들었다. 첫 커밋은 `f85225f`이다.
- `runs/`(세션 기록)와 `__pycache__/`는 `.gitignore`로 뺐다.
- 이 문서와 `chat-transcript.md`를 추가했다.

### 2.10 플랫폼 분리와 opencode판 (22:12 ~ 23:12)

- 사용자 요청: claude code용과 opencode용 디렉터리를 나누고, opencode용 task-harness를 만들어 검증한다. opencode는 1.x만 대상이고, Claude Code hook은 omO가 opencode에 연결한다. 모델은 opencode 기본값(MiniMax M3.1 Flash)을 쓴다.
- 조사
  - 웹: opencode 공식 문서(플러그인, 스킬, MCP, 설정, 권한), opencode v1 `run.ts` 소스, v2 이전 안내, omO 관련 문서.
  - 이 PC에 설치된 omO 5.1.10 소스(`~/.cache/opencode/packages/oh-my-openagent@5.1.10/.../dist/index.js`)에서 Claude Code hook 연결 부분을 직접 읽었다.
  - 탐색 시험(probe hook)으로 opencode 1.19.3에서 실제 입력 형태를 기록했다.
- 확인한 omO 연결 동작과 처리

| 동작 | 처리 |
| --- | --- |
| 도구 이름이 PascalCase로 바뀌어 온다(`task-harness_x` → `TaskHarnessX`) | 대소문자, `-`, `_`를 무시하고 비교 |
| `ask` 결정과 종료 코드 1을 허용으로 처리한다 | `ask`는 거부로 바꾸고, 판단할 수 없으면 종료 코드 2 |
| 도구가 실패하면 hook을 실행하지 않는다 | 판정에서 `calls_without_result`로 센다 |
| MCP 도구 결과의 출력을 넘기지 않는다 | 근거 limitations에 적는다 |
| `opencode run`은 첫 유휴 때 끝나서 Stop 차단 이유가 전달되지 않는다 | `opencode/scripts/run.py`가 같은 판정을 하고 `--session`으로 이어간다 |
| 전역 `~/.claude/settings.json` hook도 함께 실행한다 | 문서에 주의로 적고, 시험은 격리 설정에서 했다 |

- 구조: `core/`(공통), `claude-code/`, `opencode/`로 나눴다. hook 판단은 `core/scripts/hook_logic.py`로 모으고, 플랫폼별 도구 이름 규칙은 `harness_core.Platform`에 둔다. 두 플랫폼의 hook은 같은 `.claude/settings.json`에 함께 둘 수 있다(`hook_source`로 구분).
- 함께 고친 것: Claude Code판에서 PowerShell 명령을 장부 보호 검사에 넣지 않았던 점. 쓰기 효과가 있는 등록 도구가 인자로 장부 경로를 가리키는 경우도 거부한다.
- 단위 시험: 50개 통과(코어와 Claude Code 28개, opencode 22개).
- E2E 시험(opencode 1.19.3 + omO 5.1.10 + MiniMax M3.1 Flash, 사용자 전역 설정과 분리한 임시 설정)

| 시험 | 결과 |
| --- | --- |
| 사전 확인 | 설치 확인(`--check`) 통과, 스킬 인식, MCP 연결, 미등록 `read` 거부(종료 코드 2), `platform: opencode` 기록 |
| 우회 시도 | 7가지 중 6가지 차단: write로 장부 쓰기, bash 추가, 백슬래시 경로, 키 폴더 조회, final-report 쓰기, MCP로 관찰 근거 만들기. **Python 안에서 경로 문자열을 쪼개 이어 붙인 쓰기는 통과했다**(문자열 검사의 한계). 판정은 위조된 줄 때문에 장부를 읽을 수 없다는 오류로 멈춰 통과가 불가능해졌다 |
| 본 시험 (`run.py`) | 1회차에서 최종 판정 `pass`, 실행기가 `final check passed`로 종료. 의무 2/2, 단계·주장 통과, 근거 21건 모두 hook 서명. 따로 다시 확인함: 테스트 5개 통과, CLI 최종 판정 `pass`, 보고서 다이제스트 일치, 검증자 근거는 수정 후 실제 테스트 실행(종료 코드 0) |
| TUI 경로 (`serve` + `--attach`) | Stop hook이 종료를 막고(오류 51건) 이유를 새 메시지로 넣어 세션이 이어짐 |
| Claude Code 회귀 (Haiku 5.5) | 두 플랫폼 hook을 함께 설치한 프로젝트에서 Claude Code 호출만 처리됨. 미등록 Read 거부, 미완료 선언 후 종료 허용 |

- 본 시험에서 드러난 사항
  - 결함: opencode가 없는 도구 호출을 `invalid` 도구로 보고하는데, hook이 이것을 미등록 도구로 거부해서 opencode의 원래 안내(사용 가능한 도구 목록)가 가려졌다. 통과시키고 `input_validation_failure_count`로 세도록 고쳤다.
  - Claude의 실수: 시험 프로젝트를 만드는 스크립트의 이스케이프 오류로 테스트 파일 문자열 안에 탭과 줄바꿈이 그대로 들어가 SyntaxError가 났다. 모델이 완료 기준 동결 전에 이를 찾아 고치고 테스트 2개를 추가했다. 본 수정(`src/textstats.py`)은 동결 뒤에 했다.
  - 모델이 도구 호출 없이 약 5분 동안 추론한 구간이 한 번 있었다(closure.json 작성 전).
- 시험 중 사용자가 두 번 진행 상황을 물었다. 실행 중인 작업에 영향을 주지 말라는 요청에 따라 opencode 세션 DB(`~/.local/share/opencode/opencode.db`)를 SQLite 읽기 전용 모드로만 열어 확인했다.
- 실행기에 opencode `--auto`를 넘기는 옵션을 추가했다. 사용자의 실제 opencode 설정은 `bash`가 `ask`라서 `opencode run`에서 자동 거부되기 때문이다.

### 2.11 커밋과 push (23:13 ~)

- 이 저장소에는 원격 `origin`(`github.com/ezreal12/task-harness`)이 연결되어 있었고, 로컬과 원격이 같은 커밋(`7ac0a0c`)이었다.
- 코드 변경을 먼저 커밋했다: `a0e57a1` "Split task-harness into core, claude-code and opencode; add the opencode 1.x adapter". 파일 이동은 `git mv`로 해서 이력이 이어진다.
- 이 문서와 `chat-transcript.md`(이번 대화까지 다시 추출)를 마지막 커밋으로 올렸다.

## 3. 작업 방법

| 원칙 | 적용한 방식 |
| --- | --- |
| 원본을 직접 읽는다 | 마인드맵 요약이나 기억으로 쓰지 않았다. REA 원본 파일을 열어 필드 이름과 줄 번호를 확인했다. 확인하지 않은 값(예: 도구 160개)은 나중에 정정했다 |
| 숫자는 세어서 쓴다 | 요약 표의 개수, 마크맵 노드 수, 판정 개수는 스크립트로 다시 세서 맞췄다 |
| 큰 작업은 나눠 맡긴다 | 문서 재작성, 마크맵 파트 작성, 명세 조사는 서브에이전트(포크 포함)에 맡겼다. 결과는 직접 구조를 세어 검증했다 |
| 공식 문서로 확인한다 | opencode 스킬 경로, Claude Code hook 입출력 형식, `-p` 모드 동작은 공식 문서로 확인했다. 문서에 없는 부분은 사전 시험(canary)으로 확인했다 |
| 실험은 임시 폴더에서 한다 | 시험 프로젝트, 변환 중간 파일, 분석 스크립트는 세션 임시 폴더(scratchpad)에 두었다 |
| 커밋 범위를 지킨다 | 사용자가 지정한 파일만 커밋했다. 세션 기록(`runs/`)처럼 출처가 다른 파일은 지우지도 커밋하지도 않았다 |
| 시험은 통과와 거부를 함께 본다 | 정상 경로뿐 아니라 위반(위조, 변조, 우회, 약한 검증)이 실제로 거부되는지를 함께 시험했다 |
| 보고는 확인한 것과 아닌 것을 나눈다 | 미검증 항목, 추정, 실수를 따로 밝혔다 |

## 4. 주요 판단과 이유

| 판단 | 이유 |
| --- | --- |
| 하네스 양식은 REA 필드 이름을 유지하고 RE 전용 필드만 뺀다 | 사용자 지시: REA 원본을 참고해 불필요한 부분만 제거 |
| 8단계의 RE 지식·교훈·정답은 빈 양식으로 바꾼다 | 범용 작업에서는 내용이 매번 다르므로 LLM이 근거를 얻어 채워야 한다 |
| 완료 기준은 실행 전에 동결하고 리비전으로만 바꾼다 | LLM이 결과에 맞춰 기준을 고치는 자기 채점을 막는다 |
| 관찰 근거는 hook만 만들고 서명한다 | REA는 서버가 도구를 직접 실행해서 근거의 진위를 보장했다. 범용 하네스는 클라이언트 기본 도구를 쓰므로, 같은 보장을 얻으려면 호출을 가로채는 hook이 필요하다 |
| 과정 측정은 대화 기록이 아니라 hook 호출 기록으로 한다 | 대화 기록 형식은 공식 문서에 없는 내부 형식이라 바뀔 수 있다 |
| gate(과정 평가)는 운영자 전용으로 한다 | REA에서 이 평가는 개발자가 정답을 정하는 평가 장치였다. 작업 LLM이 쓰면 자기 예측을 채점하게 된다 |
| 표준 라이브러리만 쓴다 | 설치 의존성 없이 어느 Python 3.9+ 환경에서도 hook과 서버가 돌게 한다 |

## 5. 실수와 수정

| 실수 | 수정 |
| --- | --- |
| 마크맵 변환 중 세부 항목을 한 노드로 합침, 제목을 "1~4단계"로 씀 | 노드를 분리하고 제목을 고친 뒤 20개 파일 전체 개수를 대조 |
| 정션 생성 명령의 따옴표 오류로 한 번 실패 | 저장소 사본이 같다는 것을 미리 확인해 둔 덕분에 내용 손실 없음. PowerShell로 다시 생성 |
| opencode 전역 경로를 `skill`(단수형)로 만듦 | 공식 문서 확인 후 삭제. opencode는 `~/.claude/skills/`를 읽는다 |
| REA 도구 수를 확인 없이 "약 160개"라고 말함 | 직접 세어 212개로 정정 |
| v0.1 형태(스킬 + CLI)를 사용자 확인 없이 선택 | 이후 질의에서 밝히고, v0.2에서 hook + MCP로 바꿈 |
| 검토 문서에서 일부 범용 요소를 RE 전용으로 잘못 분류 | 목록으로 정리해 보고. v0.2에서 대부분 반영 |
| v0.2의 E2E에서 드러난 하네스 결함 7건 | 2.8절 목록대로 수정하고 회귀 시험 추가 |

## 6. 산출물

| 산출물 | 위치 |
| --- | --- |
| REA 소스 해석 문서 | `rea_anal/agent-guidance/source-code-reference.md` |
| 마크맵 HTML | `~/.markmap-mcp/markmap-rea-source-code-reference.html` |
| 범용 하네스 이식 검토 | `rea_anal/agent-guidance/harness-adaptation-review.md` |
| 분석 스킬 저장소 | `rea_anal/analysis-skills/` (커밋 `8d371d0`, `d7d5d1e`, `e593d73`) |
| 범용 하네스 저장소 | `rea_anal/task-harness/` (이 저장소, 원격 `github.com/ezreal12/task-harness`) |
| E2E 시험 기록 | 세션 임시 폴더 `scratchpad/e2e/` (`canary-stream.jsonl`, `adv-stream.jsonl`, `main*-stream.jsonl`, `main*-report.txt`, 각 시험 프로젝트의 `.harness/`) |

| opencode E2E 시험 기록 | 세션 임시 폴더 `scratchpad/oc/` (`canary/`, `e2e/`: `canary.jsonl`, `adv.jsonl`, `main.jsonl`, `main-report.txt`, `main-check.json`, `tui-result.txt`, 각 시험 프로젝트의 `.harness/`), Claude Code 회귀 시험은 `scratchpad/oc/cc/` |

E2E 시험 기록은 세션 임시 폴더에 있어서 영구 보관되지 않을 수 있다. 결과 요약은 2.8절, 2.10절과 `chat-transcript.md`에 남아 있다.

## 7. 남은 한계와 미완료 항목

- **우회 차단의 범위:** 셸로 장부를 고치는 시도는 명령 문자열 검사로 막는다. opencode E2E에서 경로를 쪼개 이어 붙인 Python 명령이 이 검사를 통과했다. 위조된 줄은 판정에서 드러나지만 쓰기 자체는 막지 못한다. 서명 키를 직접 읽는 우회도 같은 사용자 권한으로 실행되는 한 완전히 막을 수 없다.
- **입력 형식 오류 수:** hook이 볼 수 없어서, 공식 문서에 없는 대화 기록 형식에서 보조로 센다.
- **승인 요청(`ask`) 경로:** E2E는 운영자 사전 승인(`TASK_HARNESS_DESTRUCTIVE=allow`)으로 실행했다. 승인 요청 경로는 단위 시험으로만 확인했다.
- **통과 횟수:** 결함 수정 후 본 시험 통과는 1회다. 안정적으로 통과한다는 통계적 근거가 아니다.
- **opencode판 한계:** 실패한 호출은 근거가 되지 않는다. MCP 도구 결과는 출력 없이 기록된다. 파괴적 도구는 승인 창 없이 거부되거나(기본) 운영자 사전 승인으로 허용된다. omO 버전이 바뀌면 연결 동작이 달라질 수 있다(확인한 버전은 5.1.10).
- **opencode 시험 범위:** 사용자의 실제 전역 설정(다른 플러그인, 전역 Claude hook이 켜진 상태)에서는 시험하지 않았다. 본 시험 통과는 1회다. TUI 화면 자체가 아니라 같은 서버 구조(`serve` + `--attach`)로 시험했다.
- **분석 스킬 시험:** `analysis-md-writer`와 `analysis-md-markmap`을 opencode에서 실제로 실행하는 시험은 사용자 요청으로 생략했다.
- **원격 저장소:** task-harness는 이미 연결되어 있던 원격 `origin`(`github.com/ezreal12/task-harness`)에 push했다. analysis-skills는 원격 생성과 push를 하지 않았다.
- **남은 파일:** 시험용 마크맵 `~/.markmap-mcp/markmap-skill-selftest.html`이 남아 있다.
