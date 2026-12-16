"""LLM 호출 한 곳. 모든 노드가 이 함수로 LLM을 부른다.

형식이 틀리면 MAX_JSON_ATTEMPTS번까지 다시 부르고, 시도마다 llm_call 로그를 남긴다.
어느 LLM을 부를지는 실행 설정 `llm`으로 고른다: "fake"(기본, 시나리오 흉내) 또는 "openai"(실제 모델, openai_llm.py).
LLM에 보낼 데이터는 context.py가 노드별로 고르고, 지시문은 prompts.py에 있다. 둘을 합친 메시지를 _raw_call이 보낸다.
(가짜 LLM은 메시지를 쓰지 않고 크기만 로그에 남긴다.)
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

from .config import MAX_JSON_ATTEMPTS, MAX_TOTAL_LLM_CALLS
from .context import BUILDERS, build_context
from .errors import BadJSON, LLMCallError
from .fakes import fake_llm
from .openai_llm import openai_llm
from .prompts import PROMPTS, build_messages
from .runlog import get_logger

assert set(PROMPTS) == set(BUILDERS), "지시문(prompts.py)과 데이터(context.py)의 purpose가 다름"


class LLMFailed(Exception):
    """재시도를 다 써도 형식이 맞는 응답을 못 받음. attempts = 실제로 쓴 호출 수."""
    def __init__(self, msg: str, attempts: int):
        super().__init__(msg)
        self.attempts = attempts


class LLMBudgetExceeded(LLMFailed):
    """실행 1건의 전체 LLM 호출 예산을 다 씀 (한도 종료)."""


def _raw_call(llm: str, purpose: str, scenario: str, state: dict, messages: list[dict], attempt: int) -> dict:
    if llm == "openai":
        return openai_llm(purpose, state, messages)     # state는 출력 형식(양식의 절 ID)에만 쓰고 보내지 않는다
    if llm == "fake":
        return fake_llm(purpose, scenario, state, attempt)   # 시나리오 흉내에 State가 필요하다
    raise ValueError(f"모르는 LLM 설정: {llm}")


def llm_setting(config: dict) -> dict[str, str | None]:
    """이번 실행에 쓴 LLM (기록용)."""
    mode = config["configurable"].get("llm", "fake")
    return {"mode": mode, "model": os.environ.get("REPORTING_LLM_MODEL") if mode == "openai" else None}


def _size(x: Any) -> int:
    return len(json.dumps(x, ensure_ascii=False, default=str))


def call_json(node: str, purpose: str, state: dict, config: dict,
              required: tuple[str, ...] = (), budgeted: bool = True) -> tuple[dict[str, Any], int]:
    """(응답, 시도 횟수)를 돌려준다. required 키가 없으면 형식 오류로 본다.

    실패하면 LLMFailed(형식 오류 소진, 또는 실제 LLM 호출 실패) 또는 LLMBudgetExceeded(전체 예산 소진)를 던진다.
    노드가 이걸 잡아 실패 경로로 보낸다 (실행 전 → 실패 기록, 실행 중 → 모은 근거로 작성·미완).
    """
    log = get_logger(state["run_id"])
    scenario = config["configurable"].get("scenario", "normal")
    llm = config["configurable"].get("llm", "fake")
    budget = config["configurable"].get("max_llm_calls", MAX_TOTAL_LLM_CALLS)
    used = state.get("counters", {}).get("llm_calls", 0)
    context = build_context(purpose, state) # 노드별로 필요한 것만 (context.py)
    messages = build_messages(purpose, context) # 지시문(prompts.py) + 데이터
    sent = {"sent_keys": sorted(context), "sent_chars": _size(context), "state_chars": _size(state),
            "prompt_chars": len(messages[0]["content"])}
    for attempt in range(1, MAX_JSON_ATTEMPTS + 1):
        if budgeted and used + attempt - 1 >= budget:
            log.log(node, "limit_hit", "fail", f"전체 LLM 호출 예산 {budget}회 소진")
            raise LLMBudgetExceeded(f"전체 LLM 호출 예산 {budget}회 소진", attempt - 1)
        t0 = time.perf_counter()
        try:
            data = _raw_call(llm, purpose, scenario, state, messages, attempt)
            missing = [k for k in required if k not in data]
            if missing:
                raise BadJSON(f"필수 키 없음 {missing}")
        except BadJSON as e:
            ms = int((time.perf_counter() - t0) * 1000)
            log.log(node, "llm_call", "retry", f"{purpose} 시도 {attempt} 형식 오류: {e}",
                    {"purpose": purpose, "attempt": attempt}, ms)
            continue
        except LLMCallError as e:       # 인증·연결 등 호출 자체의 실패는 다시 부르지 않고 바로 실패 경로로
            ms = int((time.perf_counter() - t0) * 1000)
            log.log(node, "llm_call", "fail", f"{purpose} 호출 실패: {e}", {"purpose": purpose, "attempt": attempt}, ms)
            raise LLMFailed(f"LLM 호출 실패: {e}", attempt) from None
        ms = int((time.perf_counter() - t0) * 1000)
        log.log(node, "llm_call", "ok", f"{purpose} 시도 {attempt} 성공",
                {"purpose": purpose, "attempt": attempt, "keys": sorted(data), **sent}, ms)
        return data, attempt
    log.log(node, "limit_hit", "fail", f"{purpose} 형식 오류 {MAX_JSON_ATTEMPTS}회")
    raise LLMFailed(f"{purpose} 응답 형식 오류 {MAX_JSON_ATTEMPTS}회", MAX_JSON_ATTEMPTS)
