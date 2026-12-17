"""검증 결과 한 행 → 보고서 문장에 넣을 값들. 이름표 {vr_<검증 ID>.<이름>}이 여기 값으로 바뀐다.

값이 없는 칸은 결과에 넣지 않는다. 보고서 작성 LLM에는 값 대신 "있는 이름·없는 이름"만 보낸다 (context.py).
"""
from __future__ import annotations

from .tools import OUTCOME_KO, needs_review

ROLES = ("contributed", "distributed", "residual")
FIELD_NAMES = ("fund", "as_of", "basis", "disclosed", "computed", "difference", *ROLES, "reason", "action")

ROLE_KO = {"disclosed": "공시 TVPI", "contributed": "누적 납입액", "distributed": "누적 분배액", "residual": "잔존가치"}
_BASIS_KO = {"net_of_fees": "수수료 차감 후"}
_SCALE_KO = {"1": "", "1000": " 천", "1000000": " 백만", "1000000000": " 십억"}

# 사유 코드(API 명세의 검증 사유 코드) → 담당자가 확인할 것 (완성된 문장). LLM이 지어내지 않게 코드가 정한다
_ACTIONS = {
    "MISSING_INPUT": "누락된 입력값이 원문에 있는지 확인해 주세요.",
    "ZERO_CONTRIBUTION": "누적 납입액이 0으로 공시됐는지 원문에서 확인해 주세요.",
    "SCOPE_MISMATCH": "펀드·기준일·산출 기준이 서로 맞는지 원문에서 확인해 주세요.",
    "CURRENCY_MISMATCH": "입력값의 통화를 원문에서 확인해 주세요.",
    "INVALID_SCALE": "표의 금액 단위를 원문에서 확인해 주세요.",
    "INVALID_INPUT": "입력값의 원문 표기를 확인해 주세요.",
    "DISCLOSED_VALUE_MISSING": "공시 TVPI가 원문에 있는지 확인해 주세요.",
    "COMPARISON_POLICY_PENDING": "공시값과 재계산값의 차이를 보고 승인 여부를 판단해 주세요.",
}


def _amount(inp: dict) -> str:
    """원문 금액 표기 + 단위. 예: $100.0(USD 백만). 모르는 배율은 숫자 그대로 보여 준다."""
    scale = inp.get("scale")
    unit = f"{inp.get('currency') or ''}{_SCALE_KO.get(scale, f' ×{scale}') if scale else ''}".strip()
    gap = " " if inp["raw_value"].endswith(")") else ""     # 회계식 음수 (3.3)과 단위 괄호가 붙지 않게
    return inp["raw_value"] + (f"{gap}({unit})" if unit else "")


def validation_fields(row: dict) -> dict[str, str]:
    inputs = {i["role"]: i for i in row.get("inputs", []) if i.get("raw_value") is not None}
    out = {"fund": row.get("fund_key"), "as_of": row.get("as_of_date"),
           "basis": _BASIS_KO.get(row.get("basis"), row.get("basis"))}
    out |= {k: f"{row[c]}배" for k, c in (("disclosed", "disclosed_value"), ("computed", "computed_value"),
                                         ("difference", "difference")) if row.get(c) is not None}
    out |= {r: _amount(inputs[r]) for r in ROLES if r in inputs}
    if row.get("outcome") == "match" and row.get("unverified"):
        out["reason"], out["action"] = "원문 근거 미확인", "근거를 찾지 못한 값을 원문에서 확인해 주세요."
    elif needs_review(row):
        default = "공시값과 재계산값 불일치" if row.get("outcome") == "mismatch" else (
            OUTCOME_KO.get(row.get("outcome"), row.get("outcome") or "판정 없음"))
        out["reason"] = row.get("reason") or row.get("reason_code") or default
        out["action"] = _ACTIONS.get(row.get("reason_code"), "공시값과 재계산값의 근거를 원문에서 확인해 주세요.")
    return {k: v for k, v in out.items() if v}


def validation_note(row: dict, with_reason: bool = True, with_source: bool = True) -> str:
    """절 끝에 코드가 붙이는 표시: 확인 필요(사유) 또는 판정, 근거 미확인, 출처. 글에 이미 나온 사유·출처는 뺀다.
    확인 필요 = 판정이 보류·불일치, 근거 미확인 = 값의 원문을 찾지 못함. 서로 다른 문제라 따로 표시한다."""
    if row.get("outcome") != "match":
        judged = f"[확인 필요: {validation_fields(row)['reason']}]" if with_reason else "[확인 필요]"
    else:
        judged = f"(판정 {OUTCOME_KO.get(row.get('outcome'), row.get('outcome'))})"
    if missing := row.get("unverified"):
        judged += f" [근거 미확인: {'·'.join(ROLE_KO.get(r, r) for r in missing)}]"
    if not with_source:
        return judged
    page = disclosed_page(row)
    return judged + f" [출처 파일 {row['file_id']}" + (f" p.{page}]" if page else "]")


def disclosed_page(row: dict) -> int | None:
    """공시 TVPI 값이 있는 쪽 (출처 표시용). 공시값이 없으면 다른 입력값의 쪽."""
    pages = {i["role"]: ev["page"] for i in row.get("inputs", []) for ev in i.get("evidence", []) if ev.get("role") == "VALUE"}
    return pages.get("disclosed") or next(iter(pages.values()), None)
