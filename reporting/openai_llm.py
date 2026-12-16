"""실제 LLM(OpenAI) 호출. llm._raw_call이 `llm="openai"`일 때만 부른다.

출력 형식은 목적(purpose)별 JSON 스키마로 강제한다 (구조화 출력). 노드는 tasks[].sections 같은 칸을 바로 꺼내 쓰므로
칸이 빠지거나 타입이 다르면 안 된다. 내용이 맞는지(펀드·기간·이름표)는 지금처럼 계획 검사·보고서 검사가 본다.

환경 변수: OPENAI_API_KEY, REPORTING_LLM_MODEL (.env.example 참고)
"""
from __future__ import annotations

import functools
import json
import os
from typing import Any

from .config import LLM_MAX_OUTPUT_TOKENS, LLM_TIMEOUT_SECONDS
from .errors import BadJSON, LLMCallError
from .tools import TOOL_SCHEMAS

_STR, _INT = {"type": "string"}, {"type": "integer"}


def _obj(props: dict[str, Any]) -> dict[str, Any]:
    # strict 모드 규칙: 모든 칸이 required, 추가 칸 금지. 없어도 되는 칸은 null을 허용한다
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def _arr(items: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": items}


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}]}


def _evidence_ids(state: dict) -> list[str]:
    """지금까지 조회한 검증 결과에 달린 원문 근거 ID (근거 조회에서 고를 수 있는 값)."""
    return sorted({ev["evidence_id"] for e in state.get("evidence", {}).values()
                   for inp in e.get("inputs", []) for ev in inp["evidence"]})


def output_schema(purpose: str, state: dict) -> dict[str, Any]:
    """목적별 출력 형식. 절 ID는 양식에서, 툴 이름·인자는 tools.TOOL_SCHEMAS에서 가져온다."""
    sections = [s["id"] for s in state["template"]["sections"]]
    if purpose in ("plan", "replan"):
        return _obj({"tasks": _arr(_obj({
            "id": _INT, "goal": _STR, "sections": _arr({"type": "string", "enum": sections}), "period": _STR,
            "targets": _arr(_STR), "depends_on": _arr(_INT), "done_criteria": _arr(_STR)}))})
    if purpose == "tool_choice":
        args = {a: _nullable({**_STR, "description": d}) for s in TOOL_SCHEMAS.values() for a, d in s["args"].items()}
        # 자유 문자열로 두면 실제 모델이 "201 Herb"처럼 ID 뒤에 엉뚱한 글자를 붙인다 → 있는 ID 중에서만 고르게
        ids = _evidence_ids(state)
        args["evidence_id"] = _nullable({**args["evidence_id"]["anyOf"][0], "enum": ids}) if ids else {"type": "null"}
        return _obj({"action": {"type": "string", "enum": ["call", "done"]},
                     "tool": _nullable({"type": "string", "enum": list(TOOL_SCHEMAS)}),
                     "args": _obj(args), "reason": _STR})
    if purpose == "progress":
        return _obj({"decision": {"type": "string", "enum": ["continue", "replan", "finish"]}, "reason": _STR})
    if purpose == "compose":
        return _obj({"sections": _obj({s: _STR for s in sections})})
    if purpose == "followup":
        return _obj({"in_scope": {"type": "boolean"}, "answer": _STR,
                     "topics": _arr({"type": "string", "enum": ["values", "calculation", "steps", "lookups"]})})
    raise ValueError(f"unknown purpose: {purpose}")


def _drop_null_args(out: dict) -> dict:
    """스키마 때문에 null로 채워 온 툴 인자를 뺀다 (인자 없는 툴에 evidence_id=None이 넘어가지 않게)."""
    if isinstance(out.get("args"), dict):
        out["args"] = {k: v for k, v in out["args"].items() if v is not None}
    return out


@functools.cache
def _client():
    import openai   # 가짜 LLM만 쓸 때는 필요 없어서 여기서 부른다
    return openai.OpenAI(timeout=LLM_TIMEOUT_SECONDS)   # 연결 오류·429·5xx는 SDK가 2번까지 다시 시도한다


def openai_llm(purpose: str, state: dict, messages: list[dict]) -> dict:
    import openai
    model = os.environ.get("REPORTING_LLM_MODEL")
    if not model:
        raise LLMCallError("REPORTING_LLM_MODEL 환경 변수가 없음")
    try:
        resp = _client().chat.completions.create(
            model=model, messages=messages, max_completion_tokens=LLM_MAX_OUTPUT_TOKENS,
            response_format={"type": "json_schema", "json_schema": {
                "name": purpose, "strict": True, "schema": output_schema(purpose, state)}})
    except openai.OpenAIError as e:
        # 오류 본문에는 키 일부가 들어올 수 있어 종류와 코드만 남긴다
        raise LLMCallError(f"{type(e).__name__} {getattr(e, 'code', None) or ''}".strip()) from None
    choice = resp.choices[0]
    if choice.finish_reason != "stop" or not choice.message.content:   # 길이 초과로 잘림·거절
        raise BadJSON(f"응답이 끝나지 않음 (finish_reason={choice.finish_reason})")
    try:
        return _drop_null_args(json.loads(choice.message.content))
    except json.JSONDecodeError as e:
        raise BadJSON(f"응답이 JSON이 아님: {e.msg}") from None
