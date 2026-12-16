"""툴 정의 (틀). 칸 이름과 모양은 API 명세(docs/api-draft.md)의 2단계 검증·근거 API를 따른다.

지금: 설명(TOOL_GUIDE)만 연결됨 → context.py가 작업 계획·실행기 입력에 씀.
      툴 함수는 몸통이 비어 있고, 실행은 계속 fakes.TOOLS가 한다.
나중에: 함수 안을 저장소 조회 함수(검증 조회·판본별 근거 조회) 호출로 채우고,
      nodes.py의 `from .fakes import TOOLS` 대신 이 툴을 쓴다.
      (선택) 실행기를 모델 툴 호출 기능으로 바꾸면 function_schemas()를 tools=로 넘긴다. 지금은 JSON 한 걸음씩.

첫 범위는 검증 결과 하나(TVPI)라 툴은 두 개다. 지표 조회·비교 판정·규정 검색은 해당 범위가 생길 때 다시 둔다.

모든 툴: 조회 전용(쓰기 없음). 행마다 `id`가 보고서 이름표 {id}가 되는 참조 ID다.
  - 검증 결과는 `vr_<검증 ID>`, 원문 근거는 `ev_<근거 ID>` (DB ID는 숫자 문자열, 접두어는 에이전트 안에서만)
  - 팀 용어의 "근거 ID"는 원문 위치(원문 근거)의 ID다.
범위 고정: 검증 ID·파일 ID는 LLM이 고르지 않고, 실행기가 요청에서 고정한 범위(state["scope"])로 넣는다 (scope_args).
"""
from __future__ import annotations

from typing import Any

# 툴 이름 → 정의
#   args       = LLM이 고르는 인자
#   scope_args = 실행기가 범위(state["scope"])에서 넣는 인자 — 다른 검증·다른 판본이 섞이지 않게
#   returns    = 행마다 돌려줄 칸 (API 명세 응답 + 참조 ID `id`)
#   db         = 읽는 테이블 (ERD)
TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "검증 결과 조회": {
        "fn": "get_validation",
        "args": {},
        "scope_args": ["validation_id"],
        "summary": "검증 결과 하나: 계산 상태·판정·보류 사유·공시값·재계산값·차이, 입력값(역할·원문 값·배율 적용 값·단위·통화·배율)과 입력별 원문 근거 목록",
        "returns": ["id", "validation_id", "file_id", "fund_key", "expected_as_of_date", "as_of_date", "basis",
                    "rule_code", "rule_version", "calculation_status", "outcome", "reason_code", "reason",
                    "disclosed_value", "computed_value", "difference", "inputs"],
        "db": "validation_result + validation_input → observation → observation_evidence",
    },
    "근거 조회": {
        "fn": "get_evidence",
        "args": {"evidence_id": "원문 근거 ID (검증 결과 inputs[].evidence[].evidence_id)"},
        "scope_args": ["file_id"],
        "summary": "같은 판본의 원문 근거 하나: 쪽·위치·종류·원문",
        "returns": ["id", "file_id", "evidence_id", "page", "locator", "kind", "raw_text"],
        "db": "source_block",
    },
}

# 양식 절의 needs에 쓰는 근거 이름. 실행기가 이 근거는 LLM에 맡기지 않고 작업마다 먼저 조회한다 (nodes._required_lookups)
NEED_VALIDATION, NEED_SOURCES = "검증 결과", "입력값 원문"

# 판정 → 한글. 허용오차·반올림 정책 전까지 판정은 held라 대부분 검토 대기가 된다
OUTCOME_KO = {"held": "보류", "match": "일치", "mismatch": "불일치"}


def needs_review(row: dict) -> bool:
    """검증 결과 행이 담당자 확인 대상인지. 일치만 빼고 보류·불일치·모르는 판정은 모두 대상 (자동 통과 없음).
    판정이 일치여도 원문을 찾지 못한 입력값(unverified)이 있으면 대상이다."""
    return "calculation_status" in row and (row.get("outcome") != "match" or bool(row.get("unverified")))


# 작업 계획·실행기 입력용 요약 (context.py가 씀)
TOOL_GUIDE = {name: {"args": s["args"], "returns": s["summary"]} for name, s in TOOL_SCHEMAS.items()}


def function_schemas() -> list[dict]:
    """(아직 안 씀) 실행기를 모델 툴 호출 기능으로 바꿀 때 tools=에 넘길 형식. 범위 인자는 LLM에 보이지 않는다."""
    return [{"type": "function", "function": {
                "name": s["fn"], "description": f"{name}: {s['summary']}",
                "parameters": {"type": "object", "required": list(s["args"]),
                               "properties": {a: {"description": d} for a, d in s["args"].items()}}}}
            for name, s in TOOL_SCHEMAS.items()]


# ------------------------------------------------------------------ 진짜 툴 (몸통은 저장소 조회 함수가 나온 뒤)
def get_validation(validation_id: str) -> list[dict]:
    raise NotImplementedError("TODO: 검증 결과 ID로 판정·입력값·원문 근거 조회 (2단계 저장소 함수)")


def get_evidence(file_id: str, evidence_id: str) -> list[dict]:
    raise NotImplementedError("TODO: 같은 판본의 원문 근거 조회 (다른 파일의 근거는 없음)")


TOOLS = {name: globals()[s["fn"]] for name, s in TOOL_SCHEMAS.items()}   # 아직 안 씀 (지금은 fakes.TOOLS)
