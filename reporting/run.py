"""시나리오 실행기.

  python -m reporting.run                     # normal 한 번
  python -m reporting.run --scenario reject   # 시나리오 하나
  python -m reporting.run --all               # 전부
  python -m reporting.run --llm openai        # 실제 LLM으로 (키·모델은 환경 변수, 시나리오의 가짜 응답은 안 씀)
  python -m reporting.run --data 입력.json --validation-id 10   # 합성 데이터 대신 JSON 파일로
  python -m reporting.run --ask               # 담당자 확인을 직접 입력 (approve / reject 사유)

로그: logs/{run_id}.jsonl, 최종 기록: logs/{run_id}_report.json, 추적 기록: logs/{run_id}_trace.md (실행한 위치 기준, REPORTING_LOG_DIR로 변경)
"""
from __future__ import annotations

import argparse
import uuid
from datetime import datetime

from langgraph.types import Command

from .fakes import TEMPLATES
from .fields import ROLE_KO
from .graph import build_graph
from .runlog import get_logger
from .source import SourceError, load_json
from .tools import OUTCOME_KO

APPROVE = {"action": "approve", "reason": "", "reviewer": "담당자"}
REJECT = {"action": "reject", "reason": "공시 TVPI 원문 재확인 필요", "reviewer": "담당자"}
# 요청은 API 명세 POST /reports 모양: 양식 코드 + 검증 결과 ID (합성 데이터: 10 = 최초 1.30배, 11 = 정정 1.35배, 12 = 일치 예, 13 = 금액 누락, 14 = 공시 누락, 15 = 불일치 예, 16 = 기준일 다름, 17 = 원문 없음)
BASE = {"template_code": "tvpi", "validation_id": "10", "reviews": [APPROVE]}

# 시나리오: 흐름도의 갈림길을 하나씩 타 보게 만든 것
SCENARIOS = {
    "normal":       {**BASE},                                                   # 정상 → 담당자 승인
    "no_issue":     {**BASE, "validation_id": "12"},                           # 판정 일치 예 → 검토 대기 없어도 담당자 확인
    "correction":   {**BASE, "validation_id": "11"},                           # 정정 판본의 검증 결과 → 정정 파일 근거만 인용
    "missing_input": {**BASE, "validation_id": "13"},                          # 필수 금액 누락 → 계산 보류, 있는 값만 쓰고 확인 필요
    "no_disclosed": {**BASE, "validation_id": "14"},                           # 공시 TVPI 누락 → 재계산값만 쓰고 확인 필요
    "mismatch":     {**BASE, "validation_id": "15"},                           # 판정 불일치 예 → 확인 필요
    "period_mismatch": {**BASE, "validation_id": "16"},                        # 요청·문서 기준일 다름 → 계산 보류, 문서 기준일로 쓰고 확인 필요
    "unverified":   {**BASE, "validation_id": "17"},                           # 판정은 일치지만 잔존가치 원문 없음 → 근거 미확인
    "missing_info": {**BASE, "validation_id": None, "reviews": []},            # 검증 결과 ID 없는 요청 → 코드가 바로 작성 보류
    "unsupported_template": {**BASE, "template_code": "irr", "reviews": []},   # 지원하지 않는 양식 → 작성 보류
    "json_retry":   {**BASE},                                                   # 작업 계획 LLM 형식 오류 1회 → 재시도
    "plan_retry":   {**BASE},                                                   # 계획 검사 위반 → 1회 재계획 → 통과
    "plan_fail":    {**BASE, "reviews": []},                                    # 다시 짜도 위반 → 작성 보류
    "replan":       {**BASE},                                                   # 진행 판단이 재계획 선택 → 완료 보존·나머지 교체
    "replan_fail":  {**BASE},                                    # 재계획이 검사에 걸림 → 모은 근거로 작성·미완 표시
    "tool_limit":   {**BASE},                                                   # 툴 호출 한도 → 미완 표시
    "rewrite":      {**BASE},                                                   # 보고서 검사 위반 → 1회 재작성
    "reject":       {**BASE, "reviews": [REJECT]},                              # 담당자 반려
    "review_retry": {**BASE, "reviews": [{"action": "ok"}, APPROVE]},        # 잘못된 응답 → 다시 요청
    # ---- 실패 경로
    "llm_fail":     {**BASE, "reviews": []},                                    # 작업 계획 LLM 형식 오류 3회 → 실패 기록
    "tool_error":   {**BASE},                                                   # 툴 에러 → 죽지 않고 계속, 미완 표시
    "budget":       {**BASE, "max_llm_calls": 5},                               # 전체 LLM 예산 소진 → 모은 근거로 작성·미완
    "wrong_period": {**BASE},                                                   # 계획이 다른 기준일 → 계획 검사에서 걸림 → 다시
    "cycle":        {**BASE},                                                   # 작업 순환 의존 → 계획 검사에서 걸림 → 다시
}


def _ask(payload: dict) -> dict:
    print("\n── 담당자 확인 ──")
    if payload.get("error"):
        print(f"  (직전 응답 오류: {payload['error']})")
    titles = {s["id"]: s["title"] for t in TEMPLATES.values() for s in t["sections"]}
    for section, text in payload["draft"].items():
        print(f"  [{titles.get(section, '안내')}]\n  {text}\n")
    for it in payload["items"]:
        outcome = OUTCOME_KO.get(it["outcome"], it["outcome"] or "판정 없음")
        page = f" p.{it['page']}" if it["page"] else ""   # 공시값 근거가 없으면 쪽도 없다
        why = it["reason"] or it["reason_code"]
        if it["unverified"]:
            why = " / ".join(filter(None, [why, "근거 미확인 " + "·".join(ROLE_KO[r] for r in it["unverified"])]))
        print(f"  · 검증 {it['validation_id']} {outcome}{f': {why}' if why else ''}  [파일 {it['file_id']}{page}]")
    ans = input("  approve / reject 사유 > ").strip()
    if ans.startswith("reject"):
        return {"action": "reject", "reason": ans[6:].strip(), "reviewer": "사용자"}
    return {"action": ans, "reason": "", "reviewer": "사용자"}


def run(name: str, ask: bool = False, llm: str = "fake", data: str | None = None, validation_id: str | None = None) -> str:
    """시나리오 하나를 실행한다. data·validation_id를 주면 합성 데이터 대신 JSON 파일의 그 검증 결과로 쓴다."""
    sc = SCENARIOS[name] | ({"validation_id": validation_id} if data else {})
    run_id = f"{datetime.now():%m%d-%H%M%S}-{name}-{uuid.uuid4().hex[:6]}"   # 같은 초에 여러 번 실행해도 기록이 덮어써지지 않게
    print(f"\n===== {name}  (run_id={run_id}) =====")
    app = build_graph()
    cfg = {"configurable": {"thread_id": run_id, "scenario": name, "llm": llm, "data": data}}
    if "max_llm_calls" in sc:
        cfg["configurable"]["max_llm_calls"] = sc["max_llm_calls"]
    init = {"run_id": run_id, "request": {"request_id": str(uuid.uuid4()), "template_code": sc["template_code"],
                                          "validation_id": sc["validation_id"]}}
    result = app.invoke(init, cfg)
    answers = iter(sc["reviews"])
    while "__interrupt__" in result:
        payload = result["__interrupt__"][0].value
        resp = _ask(payload) if ask else next(answers)
        get_logger(run_id).log("human_review", "resume", summary=f"담당자 응답 {resp}", data={"response": resp})
        result = app.invoke(Command(resume=resp), cfg)
    return result["status"]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--scenario", default="normal", choices=sorted(SCENARIOS))
    p.add_argument("--all", action="store_true")
    p.add_argument("--ask", action="store_true")
    p.add_argument("--llm", default="fake", choices=["fake", "openai"])
    p.add_argument("--data", help="공통 입력 JSON 경로 (모양은 source.py)")
    p.add_argument("--validation-id", help="--data 파일에서 쓸 검증 결과 ID")
    a = p.parse_args()
    if bool(a.data) != bool(a.validation_id) or (a.data and a.all):
        p.error("--data와 --validation-id는 함께 쓰고, --all과는 같이 쓸 수 없음")
    if a.data:
        try:
            load_json(a.data)                    # 모양이 틀리면 실행 전에 알린다
        except SourceError as e:
            p.error(str(e))
    if a.all and a.llm != "fake":
        p.error("--all은 가짜 LLM 갈림길 확인용 (실제 LLM은 --scenario로 하나씩)")
    names = list(SCENARIOS) if a.all else [a.scenario]
    results = {n: run(n, a.ask, a.llm, a.data, a.validation_id) for n in names}
    print("\n===== 결과 =====")
    for n, s in results.items():
        print(f"  {n:<13} {s}")


if __name__ == "__main__":
    main()
