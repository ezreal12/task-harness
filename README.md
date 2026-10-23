# task-harness

여러 단계나 여러 세션에 걸치는 작업을 서명된 근거 장부, 실행 전에 동결한 완료 기준, 최종 완료 판정으로 관리하는 범용 작업 하네스다.
REA(reverse-engineer-anything)의 8단계 통제 구조(지시 → 계약 → 근거 → 지속 → 완성 → 복구 → 제약 → 측정/검증)를 옮겼다.
Claude Code와 opencode 1.x를 지원한다. opencode 2.x는 지원하지 않는다.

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

opencode판의 `--check`는 opencode가 1.x인지, omO 플러그인이 설정에 있는지, omO의 `claude_code.hooks`가 꺼져 있지 않은지, MCP 서버가 등록됐는지 확인한다.

opencode에서 대화 없이 실행할 때:

```
python opencode/scripts/run.py --project <프로젝트> "<지시>"
```

## 시험

```
python -m unittest discover -s tests -v
```

E2E 시험 결과와 알려진 한계는 `docs/work-history.md`에 있다.
