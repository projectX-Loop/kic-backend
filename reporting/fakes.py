"""가짜 양식·데이터·툴·LLM. 실제 LLM·툴·데이터가 붙기 전까지 흐름과 로그를 확인하는 용도.

※ 이 파일의 펀드·관측값·검증 값은 모두 **합성(SYNTHETIC)** 이다. 실제 PDF 추출 결과가 아니다.

- 데이터 모양은 API 명세(docs/api-draft.md)의 `GET /validations/{id}`·`GET /documents/{file_id}/evidence/{id}` 응답을 따른다.
  금융 수치는 십진 문자열, 모르는 값은 None. 허용오차·반올림 정책 전까지 `outcome`은 `held`다.
- 툴 2개는 아래 합성 데이터를 돌려준다. 툴 이름·칸은 tools.py를 따른다. JSON 파일을 읽는 툴은 source.py에 있다.
- 가짜 LLM은 시나리오별로 정해 둔 응답을 돌려준다. 진짜 LLM을 붙여도 갈림길 테스트용으로 남긴다.
"""
from __future__ import annotations

from typing import Any

from .config import MAX_TASKS
from .errors import BadJSON
from .fields import validation_fields
from .tools import NEED_SOURCES, NEED_VALIDATION, TOOL_SCHEMAS

# ------------------------------------------------------------------ 양식 (첫 범위 1종)
TEMPLATES: dict[str, dict[str, Any]] = {
    "tvpi": {
        "template_code": "tvpi",
        "name": "TVPI 운용성과 보고",
        "rule_code": "TVPI",          # 이 양식으로 쓸 수 있는 검증 규칙
        "sections": [
            {"id": "performance", "title": "TVPI 성과", "required": True,
             "needs": [NEED_VALIDATION, NEED_SOURCES],   # 이 절을 쓰는 데 필요한 근거 (코드가 꼭 조회하고, 작업 계획의 완료 기준이 된다)
             "must_show": ["disclosed", "computed"]},   # 검증 결과에 있으면 꼭 보여야 할 값 (없으면 보고서 검사에서 걸린다)
            {"id": "issues", "title": "검토 필요 항목", "required": True, "needs": [NEED_VALIDATION]},
        ],
    }
}

# ------------------------------------------------------------------ 합성 데이터 (SYNTHETIC — 실제 PDF 아님)
SYNTHETIC = True
_FUND, _AS_OF, _BASIS = "Synthetic Fund", "2026-03-31", "net_of_fees"
_TABLE = "Performance Summary"


def _money(role: str, raw: str, value: str, ev: str, row: str, unit_ev: str) -> dict:
    return {"role": role, "observation_id": str(1000 + int(ev)), "raw_value": raw, "value": value,
            "unit": "money", "currency": "USD", "scale": "1000000",
            "evidence": [{"role": "VALUE", "evidence_id": ev, "page": 1, "locator": f"{_FUND} / {row}"},
                         {"role": "UNIT", "evidence_id": unit_ev, "page": 1, "locator": "table / unit"}]}


def _multiple(raw: str, value: str, ev: str) -> dict:
    return {"role": "disclosed", "observation_id": str(1000 + int(ev)), "raw_value": raw, "value": value,
            "unit": "multiple", "currency": None, "scale": "1",
            "evidence": [{"role": "VALUE", "evidence_id": ev, "page": 1, "locator": f"{_FUND} / TVPI"}]}


def _validation(vid: str, file_id: str, outcome: str, reason_code: str | None, reason: str | None,
                disclosed: str | None, computed: str | None, difference: str | None, inputs: list[dict]) -> dict:
    return {"validation_id": vid, "file_id": file_id, "fund_key": _FUND, "expected_as_of_date": _AS_OF,
            "as_of_date": _AS_OF, "basis": _BASIS, "rule_code": "TVPI", "rule_version": "1",
            "calculation_status": "held" if computed is None else "computed", "outcome": outcome, "reason_code": reason_code, "reason": reason,
            "disclosed_value": disclosed, "computed_value": computed, "difference": difference, "inputs": inputs}


_POLICY = ("COMPARISON_POLICY_PENDING", "허용오차·반올림 정책 미정으로 판정 보류")

# 검증 결과 (검증 ID → GET /validations/{id} 응답)
VALIDATIONS: dict[str, dict[str, Any]] = {
    # 최초 PDF(파일 1): 납입 100 · 분배 60 · 잔존 70 → 1.30배
    "10": _validation("10", "1", "held", *_POLICY, "1.30", "1.30", "0.00", [
        _money("contributed", "$100.0", "100000000", "101", "Total Capital Contributed", "103"),
        _money("distributed", "$60.0", "60000000", "102", "Total Distributions", "103"),
        _money("residual", "$70.0", "70000000", "104", "Net Asset Value", "103"),
        _multiple("1.30x", "1.30", "105"),
    ]),
    # 정정 PDF(파일 2): 잔존 70 → 75 → 1.35배. 모든 근거가 정정 판본(파일 2)을 가리킨다
    "11": _validation("11", "2", "held", *_POLICY, "1.35", "1.35", "0.00", [
        _money("contributed", "$100.0", "100000000", "201", "Total Capital Contributed", "203"),
        _money("distributed", "$60.0", "60000000", "202", "Total Distributions", "203"),
        _money("residual", "$75.0", "75000000", "204", "Net Asset Value", "203"),
        _multiple("1.35x", "1.35", "205"),
    ]),
    # 판정 정책이 생긴 뒤를 가정한 일치 예 (파일 3): 검토 대기 항목이 없는 흐름 확인용
    "12": _validation("12", "3", "match", None, None, "1.20", "1.20", "0.00", [
        _money("contributed", "$100.0", "100000000", "301", "Total Capital Contributed", "303"),
        _money("distributed", "$50.0", "50000000", "302", "Total Distributions", "303"),
        _money("residual", "$70.0", "70000000", "304", "Net Asset Value", "303"),
        _multiple("1.20x", "1.20", "305"),
    ]),
    # 필수 금액 누락 (파일 4): 분배·잔존이 없어 계산 보류, 공시값만 있다
    "13": _validation("13", "4", "held", "MISSING_INPUT", "누적 분배액과 잔존가치 누락", "1.40", None, None, [
        _money("contributed", "$100.0", "100000000", "401", "Total Capital Contributed", "403"),
        _multiple("1.40x", "1.40", "405"),
    ]),
    # 공시 TVPI 누락 (파일 5): 재계산값만 있고 차이는 없다
    "14": _validation("14", "5", "held", "DISCLOSED_VALUE_MISSING", "공시 TVPI 누락", None, "1.50", None, [
        _money("contributed", "$100.0", "100000000", "501", "Total Capital Contributed", "503"),
        _money("distributed", "$80.0", "80000000", "502", "Total Distributions", "503"),
        _money("residual", "$70.0", "70000000", "504", "Net Asset Value", "503"),
    ]),
    # 판정 정책이 생긴 뒤를 가정한 불일치 예 (파일 6): 공시 1.62배, 재계산 1.58배
    "15": _validation("15", "6", "mismatch", None, None, "1.62", "1.58", "-0.04", [
        _money("contributed", "$100.0", "100000000", "601", "Total Capital Contributed", "603"),
        _money("distributed", "$60.0", "60000000", "602", "Total Distributions", "603"),
        _money("residual", "$98.0", "98000000", "604", "Net Asset Value", "603"),
        _multiple("1.62x", "1.62", "605"),
    ]),
    # 기준일 불일치 (파일 7): 요청은 2026-03-31, 문서는 2025-12-31 → 금액은 다 있지만 계산 보류
    "16": _validation("16", "7", "held", "SCOPE_MISMATCH", "요청 기준일과 문서 기준일 불일치", "1.25", None, None, [
        _money("contributed", "$100.0", "100000000", "701", "Total Capital Contributed", "703"),
        _money("distributed", "$55.0", "55000000", "702", "Total Distributions", "703"),
        _money("residual", "$70.0", "70000000", "704", "Net Asset Value", "703"),
        _multiple("1.25x", "1.25", "705"),
    ]) | {"as_of_date": "2025-12-31"},
    # 판정은 일치지만 잔존가치의 원문을 찾을 수 없는 예 (파일 8) → 근거 미확인. 수치 불일치와는 다른 문제다
    "17": _validation("17", "8", "match", None, None, "1.25", "1.25", "0.00", [
        _money("contributed", "$100.0", "100000000", "801", "Total Capital Contributed", "803"),
        _money("distributed", "$45.0", "45000000", "802", "Total Distributions", "803"),
        _money("residual", "$80.0", "80000000", "804", "Net Asset Value", "803"),
        _multiple("1.25x", "1.25", "805"),
    ]),
}
_NO_SOURCE = {("8", "804")}   # 검증 결과에는 ID가 있지만 조회하면 나오지 않는 근거

# 원문 근거 ((파일 ID, 근거 ID) → GET /documents/{file_id}/evidence/{id} 응답의 나머지 칸)
EVIDENCE: dict[tuple[str, str], dict[str, Any]] = {}
for _v in VALIDATIONS.values():
    for _inp in _v["inputs"]:
        for _ev in _inp["evidence"]:
            _raw = "USD in millions" if _ev["role"] == "UNIT" else _inp["raw_value"]
            EVIDENCE[(_v["file_id"], _ev["evidence_id"])] = {
                "page": _ev["page"], "locator": _ev["locator"], "kind": "cell", "raw_text": _raw}
EVIDENCE = {k: v for k, v in EVIDENCE.items() if k not in _NO_SOURCE}


# ------------------------------------------------------------------ 툴 2개 (조회 전용)
# 검증 ID·파일 ID는 실행기가 범위(state["scope"])에서 넣는다 (tools.TOOL_SCHEMAS의 scope_args).
def get_validation(validation_id: str) -> list[dict]:
    v = VALIDATIONS.get(validation_id)
    return [] if v is None else [{"id": f"vr_{validation_id}", **v}]


def get_evidence(file_id: str, evidence_id: str) -> list[dict]:
    e = EVIDENCE.get((file_id, evidence_id))      # 다른 파일의 근거는 없음 (판본 섞임 방지)
    return [] if e is None else [{"id": f"ev_{evidence_id}", "file_id": file_id, "evidence_id": evidence_id, **e}]


# 툴 이름 → 함수: 이름은 tools.TOOL_SCHEMAS 한곳에서. 가짜 함수가 빠지면 여기서 바로 에러
TOOLS = {name: globals()[s["fn"]] for name, s in TOOL_SCHEMAS.items()}


# ------------------------------------------------------------------ 가짜 LLM
def _value_evidence(state: dict, role: str) -> str | None:
    """조회한 검증 결과에서 해당 역할 입력값의 VALUE 근거 ID (가짜 LLM이 근거 조회에 쓸 인자). 없으면 None."""
    row = state.get("evidence", {}).get(f"vr_{state['scope']['validation_id']}", {"inputs": []})
    return next((e["evidence_id"] for i in row["inputs"] if i["role"] == role for e in i["evidence"] if e["role"] == "VALUE"), None)


def _tasks(fund: str, as_of: str) -> list[dict]:
    return [
        {"id": 1, "goal": "TVPI 성과 문단", "sections": ["performance"], "period": as_of,
         "targets": [fund], "depends_on": [], "done_criteria": ["verification", "evidence"]},
        {"id": 2, "goal": "검토 필요 항목", "sections": ["issues"], "period": as_of,
         "targets": [fund], "depends_on": [], "done_criteria": ["verification"]},
    ]


def fake_llm(purpose: str, scenario: str, state: dict, attempt: int) -> dict:
    """노드 목적(purpose)과 시나리오에 따라 정해 둔 응답을 돌려준다."""
    scope = state.get("scope") or {}
    fund, as_of, vid = scope.get("fund_key"), scope.get("as_of_date"), scope.get("validation_id")

    if purpose == "plan":
        if scenario == "llm_fail":
            raise BadJSON("응답이 JSON이 아님 (계속 실패)")
        first = state.get("plan_retry", 0) == 0
        if scenario == "json_retry" and first and attempt == 1:
            raise BadJSON("응답이 JSON이 아님")
        too_many = (scenario == "plan_retry" and first) or scenario == "plan_fail"
        tasks = _tasks(fund, as_of)
        if scenario == "wrong_period" and first:   # 다른 기준일로 잘못 계획 → 계획 검사에서 걸림
            tasks[1]["period"] = "2025-12-31"
        if scenario == "cycle" and first:          # 서로 의존(순환) → 계획 검사에서 걸림
            tasks[0]["depends_on"], tasks[1]["depends_on"] = [2], [1]
        if too_many:  # 작업 수 한도(MAX_TASKS) 위반을 일부러 만든다
            tasks += [{"id": i, "goal": f"추가 작업 {i}", "sections": [], "targets": [fund], "period": as_of,
                       "depends_on": [], "done_criteria": []} for i in range(3, MAX_TASKS + 2)]
        return {"tasks": tasks}

    if purpose == "tool_choice":  # 실행기 툴 루프: 정해 둔 순서에서 이번 차례 툴 하나, 다 불렀으면 done
        task = state["plan"][state["current_task"]]
        if "performance" in task["sections"]:
            ids = [_value_evidence(state, role) for role in ("disclosed", "contributed")]
            calls = [("검증 결과 조회", {}), *(("근거 조회", {"evidence_id": i}) for i in ids if i)]
            if scenario == "tool_error":           # 인자 이름을 틀리게 줘서 툴이 에러를 내게 만든다
                calls.insert(1, ("근거 조회", {"evidenc_id": "x"}))
        else:
            calls = [("검증 결과 조회", {})]
        if scenario == "tool_limit":
            calls = calls * 3  # 툴 호출 한도(6)를 넘기게 만든다
        step = len(state.get("tool_log", []))       # 이 작업에서 이미 부른 수
        if step >= len(calls):
            return {"action": "done", "reason": "필요한 근거 다 모음"}
        name, args = calls[step]
        return {"action": "call", "tool": name, "args": args}

    if purpose == "progress":
        pending = [t for t in state["plan"] if t["status"] == "pending"]
        if scenario in ("replan", "replan_fail") and state.get("replan_count", 0) == 0:
            return {"decision": "replan", "reason": "공시 TVPI 원문 근거가 더 필요 → 남은 작업 재조정"}
        return ({"decision": "continue", "reason": "다음 작업 진행"} if pending
                else {"decision": "finish", "reason": "모든 작업 완료"})

    if purpose == "replan":  # 남은 작업만 새로 낸다 (끝난 작업은 코드가 보존)
        new = _tasks(fund, as_of)
        new[0]["goal"] = "TVPI 성과 문단(원문 근거 보강)"
        if scenario == "replan_fail":  # 재계획이 작업 수 한도를 넘기게 만든다
            new += [{"id": i, "goal": f"추가 작업 {i}", "sections": [], "targets": [fund], "period": as_of,
                     "depends_on": [], "done_criteria": []} for i in range(3, MAX_TASKS + 2)]
        return {"tasks": new}

    if purpose == "compose":
        # LLM은 값 대신 이름표 {참조ID}만 쓴다. 값·출처는 코드가 채운다.
        raw_number = scenario == "rewrite" and state.get("rewrite_count", 0) == 0
        vr = f"vr_{vid}"
        row = state.get("evidence", {}).get(vr)
        have = validation_fields(row) if row else {}
        if raw_number:
            perf = f"{fund} TVPI는 1.30배입니다."
        elif have:
            values = [f"{ko} {{{vr}.{name}}}" for name, ko in (("disclosed", "공시"), ("computed", "재계산")) if name in have]
            perf = f"{{{vr}.fund}}의 {{{vr}.as_of}} 기준 TVPI는 {', '.join(values) + '입니다' if values else '확인되지 않았습니다'}."
        else:
            perf = f"{fund}의 TVPI 검증 결과는 {{{vr}}}입니다."   # 근거를 못 모은 경우 → 모르는 이름표로 검사에 걸린다
        ev = f"ev_{_value_evidence(state, 'disclosed')}"
        if not raw_number and ev in state.get("evidence", {}):   # 원문 표기를 옮기면 직접 인용
            perf += f" 공시 원문 표기: {{{ev}}}"
        issues = "검토 필요 항목은 {n_review}건입니다."
        if "reason" in have:
            issues += f" 사유: {{{vr}.reason}}. {{{vr}.action}}"
        return {"sections": {"performance": perf, "issues": issues}}

    if purpose == "followup":
        vr = next(k for k, e in state["evidence"].items() if "calculation_status" in e)
        return {"in_scope": True, "topics": ["calculation"],
                "answer": f"{{{vr}.fund}}의 {{{vr}.as_of}} 기준 계산 입력과 원문 위치입니다."}

    raise ValueError(f"unknown purpose: {purpose}")
