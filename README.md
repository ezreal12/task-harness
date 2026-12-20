# task-harness

Last updated: 2026-12-20

여러 단계나 여러 세션에 걸치는 작업을 서명된 근거 장부, 실행 전에 동결한 완료 기준, 최종 완료 판정으로 관리하는 범용 작업 하네스다.
REA(reverse-engineer-anything)의 8단계 통제 구조(지시 → 계약 → 근거 → 지속 → 완성 → 복구 → 제약 → 측정/검증)를 옮겼다.
Claude Code와 opencode 1.x를 지원한다. opencode 2.x는 지원하지 않는다.

## 주요 기능

- **hook 기반 근거 기록**: PreToolUse가 `.harness/`의 장부 파일 직접 수정을 거부하고 모든 호출을 기록한다. PostToolUse / PostToolUseFailure가 실제 도구 입력과 출력을 서명된 관찰 근거로 기록하고 `ev_` ID를 알려준다.
- **MCP 서버 (`task-harness`)**: 장부 조회(`harness_status`), 초기화(`harness_init`), 근거 조회·파생 근거 기록(`evidence_list`, `evidence_view`, `evidence_add_derived`), unknown 관리(`unknown_add`, `unknown_update`, `unknown_list`), 완료 기준 동결(`acceptance_freeze`), 파일 다이제스트(`file_digest`), 최종 판정(`harness_check`), 미완료 선언(`declare_incomplete`)을 제공한다.
- **완료 기준 동결**: 작업 전에 `.harness/acceptance.json`을 채워 동결한다. 동결 후 변경은 `revise=true`와 이유가 필요하다.
- **종료 판정**: Stop hook이 최종 판정(`harness_check(final=true)`) 통과 전 종료를 막는다. 통과하지 못하고 끝낼 수 없으면 `declare_incomplete(reason)`으로 미완료를 선언한다.
- **사람용 CLI**: `core/scripts/harness.py`가 `init`, `status`, `evidence`, `unknown`, `freeze`, `accept-edit`, `check` 명령을 제공한다.
- **opencode 비대화 실행기**: `opencode/scripts/run.py`가 `opencode run` 단독 실행에서 Stop 판정을 대신 적용한다.

## 폴더 구조

| 폴더 | 내용 |
| --- | --- |
| `core/` | 두 플랫폼이 함께 쓰는 부분. `scripts/harness_core.py`(장부, 서명, 동결, 판정, 플랫폼별 도구 이름 규칙), `scripts/hook_logic.py`(hook의 장부 보호·근거 기록·종료 판단), `scripts/mcp_server.py`(stdio MCP 서버), `scripts/harness.py`(사람용 CLI), `templates/`(`.harness/`에 복사되는 양식), `guides/`(양식 작성 가이드) |
| `claude-code/` | Claude Code용 스킬 폴더. `SKILL.md`, `scripts/hooks.py`(Claude Code hook 어댑터), `scripts/install.py` |
| `opencode/` | opencode 1.x용 스킬 폴더. `SKILL.md`, `scripts/hooks.py`(omO가 실행하는 hook 어댑터), `scripts/install.py`, `scripts/run.py`(비대화 실행기) |
| `tests/` | `test_claude_code.py`(코어와 Claude Code 어댑터), `test_opencode.py`(opencode 어댑터, 실행기, 설치기) |
| `docs/` | 작업 이력과 대화 기록 |

## 플랫폼별 구성

| 역할 | Claude Code | opencode 1.x |
| --- | --- | --- |
| hook 실행 | Claude Code가 `.claude/settings.json`의 hook을 실행 | opencode에는 Claude Code hook이 없다. omO(oh-my-openagent) 플러그인이 `.claude/settings.json`의 hook을 읽어 실행한다 |
| MCP 서버 등록 | `.mcp.json` | `opencode.json`의 `mcp` |
| 스킬 위치 | `.claude/skills/task-harness` | `.opencode/skills/task-harness` |
| MCP 도구 이름 | `mcp__task-harness__harness_status` | `task-harness_harness_status` |
| 도구 사용 승인 | Claude Code 자체 권한 설정 | opencode 자체 `permission` 설정 |
| 실패한 호출 | PostToolUseFailure로 근거 기록 | hook이 실행되지 않음. 판정에서 `calls_without_result`로 센다 |
| 종료 판정 | Stop hook | TUI와 `serve`+`--attach`: Stop hook. `opencode run` 단독: `opencode/scripts/run.py` |

하네스는 도구를 등록받거나 사용을 제한하지 않는다. hook이 거부하는 것은 `.harness/`의 장부 파일과 서명 키를 직접 쓰는 호출뿐이다. 도구별 출처 등급은 `core/guides/evidence.md`의 표대로 코드에 고정되어 있다.

두 플랫폼의 hook은 같은 `.claude/settings.json`에 함께 들어갈 수 있다. opencode 어댑터는 omO가 붙이는 `hook_source: "opencode-plugin"`이 있는 호출만, Claude Code 어댑터는 그 표시가 없는 호출만 처리한다.

## 설치

저장소 루트에서 실행한다. Python 3.9 이상, 표준 라이브러리만 쓴다.

```
python claude-code/scripts/install.py --project <프로젝트> --link-skill
python opencode/scripts/install.py --project <프로젝트> --link-skill --check
```

설치기는 기존 설정과 병합하고 타임스탬프 백업을 남긴 뒤, 이 플랫폼의 task-harness 항목만 교체한다. `--dry-run`으로 기록될 내용을 먼저 확인할 수 있다.

opencode판의 `--check`는 opencode가 1.x인지, omO 플러그인이 설정에 있는지, omO의 `claude_code.hooks`가 꺼져 있지 않은지, MCP 서버가 등록됐는지 확인한다.

opencode에서 대화 없이 실행할 때:

```
python opencode/scripts/run.py --project <프로젝트> "<지시>"
```

`run.py`는 `--model`, `--agent`, `--max-rounds`(기본 6), `--log`, `--opencode`, `--auto` 옵션을 받는다. `opencode run`에서 `"ask"`로 지정된 권한 규칙은 응답할 사람이 없어 거부되며, `--auto`는 opencode의 `--auto`를 전달한다.

## 사용 절차 (요약)

자세한 절차와 고정 규칙은 `claude-code/SKILL.md`, `opencode/SKILL.md`에 있다.

1. `harness_status`로 초기 상태를 확인하고, 없으면 `harness_init(size)`로 `.harness/`를 만든다. `size`는 `small` / `medium` / `long`.
2. `.harness/charter.md`와 `.harness/acceptance.json`을 채우고 `acceptance_freeze`로 완료 기준을 동결한다.
3. 평소 도구로 작업한다. hook이 기록한 `ev_` ID를 결론에 붙이고, 계산·추론은 `evidence_add_derived`로 남긴다.
4. `.harness/closure.json`을 채우고 `harness_check(final=true)`가 `pass`일 때만 완료로 보고한다.

## 시험

```
python -m unittest discover -s tests -v
```

E2E 시험 결과와 알려진 한계는 `docs/work-history.md`에 있다.

## 요구사항 및 주의사항

- Python 3.9 이상, 표준 라이브러리만 사용한다.
- **opencode는 1.x만 지원한다.** opencode 2.x는 플러그인 API가 바뀌어 omO와 이 하네스가 동작하지 않는다.
- opencode판은 omO(oh-my-openagent) 플러그인이 `.claude/settings.json`의 hook을 실행하는 구조에 의존한다. omO가 없거나 `claude_code.hooks`가 꺼져 있으면 hook이 실행되지 않는다.
- hook은 프로젝트에 `.harness/` 폴더가 없을 때는 아무것도 하지 않는다.
- `.harness/`의 `evidence.jsonl`, `unknowns.jsonl`, `state.json`, `calls.jsonl`, `hook.log`(opencode는 `final-report.json` 포함)는 직접 고치지 않는다. hook이 거부하고, 서명이 맞지 않으면 판정에서 오류가 난다.
- opencode에서 실패한 도구 호출은 hook이 실행되지 않아 근거로 남지 않는다. 판정에서 `calls_without_result`로 세고, MCP 도구 결과는 출력 없이 `title`만 남아 근거 `limitations`에 적힌다.
- 운영자 설정: `TASK_HARNESS_STOP_BLOCK_CAP`(Stop hook이 연속으로 종료를 막는 최대 횟수, 기본 3. 넘으면 종료를 허용하되 `stopped_without_pass` 기록), `TASK_HARNESS_KEY_DIR`(서명 키 위치, 기본 `~/.task-harness/keys`), `TASK_HARNESS_STOP_VIA=driver`(`run.py`가 설정).
