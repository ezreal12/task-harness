# 완료 기준(acceptance.json)과 완료 결과(closure.json) 작성 가이드

- `acceptance.json`은 "무엇이 증명되어야 완료인가"다. **실행 전에** 쓰고 동결한다.
- `closure.json`은 "실제로 무엇이 증명되었나"다. 실행하면서 채운다.
- `H check --final`이 둘을 대조한다.

이 구분은 REA의 reviewed obligations(완료 기준)와 manifest bindings(완료 결과)를 그대로 따른 것이다.

## 결과를 모르는 상태에서 기준을 쓰는 법

완료 기준은 결과를 보기 전에 써야 한다. 결과를 본 뒤에 쓰면 결과에 맞춰 기준을 고르게 된다.
결과 값을 미리 알 수 없을 때는 값 대신 **확인 방법**을 쓴다.

| 나쁜 기준 | 좋은 기준 |
| --- | --- |
| "잘 동작한다" | "tests/orders 의 테스트가 모두 통과한다" |
| "응답이 409다" (아직 모르는데 짐작) | kind: condition, check: "재고 0 상품 주문 요청의 HTTP 상태를 기록한다" |
| "성능이 좋아진다" | "같은 입력 1만 건, 3회 반복에서 중앙값이 기준 리비전보다 작다" |

## authority_levels — 검증 권위 단계

이 작업에서 쓸 검증 수단을 약한 것부터 강한 것 순서로 적는다. REA의 `static` → `unit` → `packaged-process` 같은 단계를 작업마다 정하는 것이다.

- 코드 작업 예: `["static-read", "unit", "integration", "end-to-end"]`
- 문서 작업 예: `["self-review", "peer-review", "owner-approval"]`
- 데이터 작업 예: `["sample-check", "full-count", "reconciliation"]`

검사는 이 순서로 비교한다. 의무가 `integration`을 요구하는데 검증자가 `unit`이면 `verifier_authority_too_low` 오류다.

## obligations — 의무

의무 하나는 "완료라고 말하려면 반드시 증명해야 하는 결과 하나"다.

| 필드 | 쓰는 법 |
| --- | --- |
| `obligation_id` | `영역.묶음.이름` 형식의 고정 ID. 예: `api.orders.reject-out-of-stock` |
| `title` | 보장하는 것 한 문장 |
| `target.location` | 의무가 걸린 위치. 파일·함수·엔드포인트·문서 절 |
| `required` | 필수면 true. 필수 의무가 하나도 없으면 완료를 주장할 수 없다 |
| `required_case_kinds` | 덮어야 할 경우. 기본 positive / negative / malformed. 필요하면 boundary, cancellation 등을 `case_kinds`에 먼저 추가한다 |
| `required_original_authority` | 원래 요구나 기준 동작을 확인한 근거에 필요한 단계. 예: 요구사항 문서를 읽은 것이면 static-read |
| `required_fixture_authority` | 결과를 검증하는 케이스에 필요한 단계 |
| `required_verifier_authority` | 최종 검증자에 필요한 단계 |
| `requires_contract` | 결과물의 인터페이스(함수 시그니처, 스키마, 파일 형식)를 명시해야 하면 true |
| `dependency_obligation_ids` | 먼저 닫혀야 하는 다른 의무 |
| `residual_unknown_ids` | 이 의무를 닫기 전에 verified로 해결되어야 하는 unknown |
| `unavailable_authority` | 지금 확보할 수 없는 검증 단계. 비어 있지 않으면 의무가 닫히지 않는다 |
| `required_next_evidence` | 이 의무를 닫으려면 다음에 얻어야 할 근거. 다음 세션의 할 일 목록 역할을 한다 |
| `disposition` | active / blocked / out-of-scope. blocked와 out-of-scope는 기록만 되고 검증된 것으로 치지 않는다 |

의무를 너무 크게 잡으면 언제 닫히는지 판단할 수 없다. 검증 명령 하나로 확인할 수 있는 크기로 나눈다.

## stages — 완료 단계

범용 단계 5개(discover-classify, diagnose-environment, acquire-authority, preserve-contradictions, verify-closure)는 기본으로 둔다. export-replay는 진입 경로가 여럿이거나 재실행 가능성을 증명해야 하는 작업에서만 남긴다.
`{{작업 고유 단계}}` 자리는 REA의 static-analysis / reactive-scenarios / compare-authority-candidate 자리다. 작업에 맞게 정한다. 예: `implement-change` 단계에 "변경 범위가 요청 범위 안에 있음", "기존 테스트 통과"를 체크로 둔다.

각 체크는 `closure.json`의 `stage_results`에 **정확히 한 번** 나와야 한다. 여러 번 돌려서 통과한 것만 고르지 않는다.

## fail_closed_extra — 추가 실패 조건

범용 실패 조건은 검사에 내장되어 있다(실패를 성공으로 보고, pass가 아닌 상태, 근거 없음 등). 이 작업에서만 "준비 안 됨"으로 볼 상황을 문장으로 적는다. 예: "운영 DB에 쓰기가 발생함", "공개 API의 응답 필드가 바뀜".
각 문장은 `closure.json`의 `fail_closed_review`에서 같은 문장으로 `pass` 확인을 받아야 한다.

## claims — 주장

작업 결과로 내놓을 주장과 그 주장을 뒷받침할 근거의 조건이다. REA의 known-answer 평가에서 가져왔다.

```json
{
  "id": "out-of-stock-status",
  "expected": { "kind": "condition", "check": "재고 0 상품 주문 요청의 HTTP 상태를 기록한다" },
  "source": {
    "operation": "http-request",
    "authority": "controlled-replay",
    "confidence": "observed",
    "parameters": { "sku": "SKU-0" },
    "select": "/status"
  }
}
```

- `source.operation`은 근거를 만든 도구 이름이다(`Bash`, `Read`, `Edit` 등). hook이 기록하는 근거의 operation은 hook이 받은 도구 이름과 같다. opencode에서도 omO가 이름을 바꿔 넘기므로 `Bash`, `Read`처럼 첫 글자가 대문자다.
- `select`는 근거 `result` 안의 값을 가리키는 JSON Pointer다. 결과 전체는 빈 문자열 `""`이다. `"/"`는 이름이 빈 키를 가리키므로 쓰지 않는다(동결이 거부된다).
- Claude Code 도구 결과의 모양: Bash는 `{"stdout", "stderr", "interrupted", ...}`이고 **종료 코드가 없다.** 종료 코드가 필요하면 명령 끝에 `; echo "exit=$?"`를 붙이고 `/stdout`을 선택한다. Read는 `{"type", "file": {"content", ...}}`, Edit은 `{"filePath", "oldString", "newString", ...}`이다.
- opencode 도구 결과의 모양: 모든 도구가 `{"title", "output", "metadata"}`이다. bash의 출력은 `/output`, 종료 코드는 `/metadata/exit`이다. read의 `/output`은 `<path>`, `<content>` 태그와 줄 번호가 붙은 텍스트다. MCP 도구는 omO가 출력을 넘기지 않아서 `{"title"}`만 남는다.
- `source.subject`는 파일 도구(Read, Edit, Write) 근거일 때만 쓴다. Bash나 웹 도구의 근거에는 파일 대상이 없으므로 subject 키를 지운다.
- `kind: value`면 선택된 값이 `expected.value`와 같아야 하고, closure.json에 적은 값도 같아야 한다.
- `kind: condition`이면 선택이 성공하고 근거의 출처 조건이 맞으면 된다. 조건이 실제로 만족되는지는 선택된 결과를 보고 사용자나 별도 에이전트가 확인한다(`condition_needs_review` 경고에 선택된 결과의 끝부분이 함께 나온다).
- 값만 맞아서는 통과하지 못한다. 근거의 operation, authority, confidence, parameters가 모두 맞아야 한다.

이 claims는 작업별 완료 기준이다. 하네스 자체가 제대로 동작하는지 평가하는 정답 문제는 작업을 하는 LLM이 아니라 사용자나 하네스 개발자가 따로 만든다.

## gate — 과정 평가 (운영자 전용)

REA에서 과정 평가는 개발자가 정답(올바른 첫 도구, 필수 도구 순서)을 미리 정해 둔 평가 문제로 에이전트를 채점하는 장치였다. 그래서 **작업을 수행하는 LLM은 gate를 넣지 않는다.** 자기 행동을 스스로 예측해 채점하면 작업과 상관없는 예측 오류로 실패하거나, 결과에 맞춰 예측을 고치는 자기 채점이 된다. gate는 운영자나 하네스 개발자가 에이전트를 평가할 때만 넣는다.

gate가 없어도 첫 행동, 반복 호출 수, 행동 순서, 거부된 호출은 PreToolUse hook이 센 값으로 최종 보고서의 `process`에 남는다.

| 필드 | 쓰는 법 |
| --- | --- |
| `expected_first_action` | `harness_init` 이후 처음 실행되는 작업 행동의 도구 이름(예: `Read`). hook은 `.harness/`가 생긴 뒤부터 호출을 세므로, 초기화 전에 한 행동은 세지 않는다. hook이 거부한 호출, 하네스 도구, `.harness/` 양식을 다루는 호출, 이 스킬의 문서를 읽는 호출도 세지 않는다. 대상 확인 질문이 먼저 필요한 작업이면 null |
| `required_action_subsequence` | 이 순서로 반드시 거쳐야 하는 도구 이름(예: `["Read", "Edit", "Bash"]`). 사이에 다른 행동이 끼어도 된다 |

과정 평가가 필요 없는 작은 작업은 gate 키를 지운다.

## 동결

```
acceptance_freeze(approved_by="user")
```

`{{...}}` 칸이 남아 있거나 형식이 틀리면 동결이 거부된다. 동결하면 내용 다이제스트가 `state.json`에 저장되고, 사본이 `.harness/frozen/`에 남는다.
기준을 바꿔야 하면 파일을 고친 뒤 다음처럼 기록한다.

```
acceptance_freeze(approved_by="user", revise=true, reason="재고 0 대신 재고 부족 전체로 범위 확대 - 사용자 요청")
```

## closure.json 채우기

### bindings — 의무별 결과

| 필드 | 쓰는 법 |
| --- | --- |
| `owner.path` | 이 의무를 책임지는 산출물 파일. 실제로 있어야 한다. 한 산출물(경로+심볼)로 여러 의무를 닫을 수 없다 |
| `owner.owner_sha256` | 필수. `file_digest(path)`로 구한 sha256. 판정 시점의 파일과 다르면 `owner_digest_mismatch` 오류 |
| `contract` | `requires_contract`가 true면 interface / schema / type 중 하나 이상 |
| `original_cases` | 원래 요구나 기준 동작을 확인한 근거. `required_case_kinds`의 모든 종류를 덮어야 한다 |
| `fixtures` | 결과를 검증한 케이스. 역시 모든 종류를 덮고, authority가 요구 단계 이상이어야 한다 |
| `verifier` | 최종 검증. status가 pass이고, authority가 요구 단계 이상이고, `enumerated_obligation_ids`에 이 의무가 있어야 한다. `result_evidence_id`는 검증 명령을 실제로 실행했을 때 hook이 기록한 근거여야 한다. `evidence_add_derived`로 만든 근거는 `verifier_result_not_observed` 오류다 |

### stage_results, fail_closed_review, claims, gate

- `stage_results`: acceptance.json의 단계·체크마다 한 줄씩. status는 pass / fail / unknown / unsupported / truncated / skipped 중 하나이고, 근거 ID가 있어야 한다. 막힌 체크는 `capability_issue`와 `next_action`에 원인과 다음 행동을 적는다.
- `fail_closed_review`: acceptance.json의 fail_closed_extra 문장마다 한 줄씩.
- `claims`: 주장 ID, 값, 근거 ID, 확실도, 출처 등급.
- `gate`: `epistemic_cue_present`만 적는다(최종 보고에서 관찰·추측·모름을 구분했는지). 첫 행동, 반복 호출 수, 행동 순서는 PreToolUse hook이 기록한 `calls.jsonl`에서 판정이 직접 센다. 하네스 도구 호출과 `.harness/` 양식 편집은 행동으로 세지 않는다. 입력 형식 오류는 Claude Code에서는 hook이 볼 수 없어서, 대화 기록이 있을 때만 보조로 세고 그 한계를 경고로 표시한다. opencode에서는 opencode가 `invalid` 도구 호출로 보고한 횟수를 센다.

## 자주 하는 실수

- 결과를 보고 나서 기준을 쓰거나, 동결 후 기록 없이 기준을 고침 → `acceptance_changed_without_revision`
- 테스트를 여러 번 돌려 통과한 결과만 기록함 → 체크마다 정확히 한 번만 기록한다. 실패도 그대로 남긴다.
- 읽기만 해서 "동작한다"는 의무를 닫음 → 검증 단계를 authority_levels로 구분하면 검사가 거부한다.
- blocked로 바꾸고 완료라고 보고함 → `required_obligation_not_verified`
