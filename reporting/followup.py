"""후속 요청: 이미 만든 보고서에 대한 담당자 질문에 답한다.

  python -m reporting.followup <run_id> "앞서 작성한 보고서의 펀드와 기준일을 유지하고 해당 지표의 계산 입력과 원문 위치를 보여 주세요."
  (실제 LLM은 --llm openai)

펀드·기준일·판본·판정은 최초 실행 기록(*_report.json)의 값을 그대로 쓴다. 새로 조회하거나 계산하지 않는다.
  LLM  = 질문이 이 보고서 범위 안인지, 기록의 어느 부분(topics)을 보여 줄지 고르고 짧은 설명을 쓴다 (숫자는 이름표로만)
  코드 = 표와 값을 기록에서 꺼내고 설명을 검사한다. 설명이 검사에 걸리거나 LLM이 실패해도 기록은 보여 준다
결과: logs/{run_id}_followup{번호}.md / .json (최초 기록·새 조회·모델 설명을 나눠 적는다)
"""
from __future__ import annotations

import argparse
import json
from typing import Any

from . import nodes
from .config import REPORT_REWRITE
from .fakes import TEMPLATES
from .llm import LLMFailed, call_json, llm_setting
from .runlog import get_logger
from .tools import OUTCOME_KO
from .trace import REPORT_STATUS_KO, data_label, llm_label, lookups_markdown, metrics_markdown, status_label, steps_markdown, values_markdown

NODE = "후속 요청"
OUT_OF_SCOPE = "이 보고서의 펀드·기준일·지표를 벗어난 요청이라 답하지 않았습니다. 새 보고서로 요청해 주세요."
NO_EXPLANATION = "설명을 쓰지 못해 최초 실행 기록만 보여 드립니다."


def _load(run_id: str) -> dict[str, Any]:
    path = nodes.LOG_DIR / f"{run_id}_report.json"
    if not path.is_file():
        raise ValueError(f"실행 기록이 없음: {path}")
    record = json.loads(path.read_text(encoding="utf-8"))
    if "trace" not in record:
        raise ValueError(f"보고서가 없는 실행이라 후속 요청에 답할 수 없음 (상태 {record['status']}: {record['notice']})")
    return record


def _explain(state: dict, config: dict, n_review: int) -> tuple[bool, list[str], str | None, int]:
    """(범위 안인지, 보여 줄 부분, 설명, LLM 호출 수). 설명을 못 쓰면 None."""
    log, calls, topics = get_logger(state["run_id"]), 0, ["calculation"]
    for _ in range(REPORT_REWRITE + 1):
        try:
            out, n = call_json(NODE, "followup", state, config, required=("in_scope", "topics", "answer"))
        except LLMFailed as e:
            log.log(NODE, "error", "fail", f"{e} → 설명 없이 기록만")
            return True, topics, None, calls + e.attempts
        calls += n
        if not out["in_scope"]:
            log.log(NODE, "check", summary="보고서 범위를 벗어난 요청")
            return False, [], OUT_OF_SCOPE, calls
        topics = out["topics"] or topics
        v = nodes.text_violations("answer", out["answer"], state["evidence"], state["scope"])
        log.log(NODE, "check", "fail" if v else "ok", "; ".join(v) if v else "위반 없음", {"violations": v, "topics": topics})
        if not v:
            return True, topics, nodes.fill_tags(out["answer"], state["evidence"], {"n_review": n_review}), calls
        state = {**state, "check": {"violations": v}}
    return True, topics, None, calls


def _markdown(record: dict, result: dict) -> str:
    titles = {s["id"]: s["title"] for s in TEMPLATES[record["request"]["template_code"]]["sections"]}
    parts = {"values": ("보고서에 나온 값의 출처", lambda: values_markdown(record, titles)),
             "calculation": ("계산과 판정, 원문 위치", lambda: metrics_markdown(record)),
             "steps": ("작업 단계", lambda: steps_markdown(record, titles)),
             "lookups": ("조회 기록", lambda: lookups_markdown(record))}
    kept = result["kept"]
    out = [f"# 후속 요청 · {record['run_id']}", "", f"> {' '.join(result['question'].split())}", "",
           f"- 보고서 상태: {status_label(record)}",
           f"- 유지한 조건: {kept['fund_key']} · 기준일 {kept['as_of_date']} · 파일 {kept['file_id']} · 검증 {kept['validation_id']}",
           f"- 유지한 판정: {'·'.join(OUTCOME_KO.get(o, o or '판정 없음') for o in kept['outcomes']) or '없음'}",
           f"- LLM: {llm_label(result['llm'])}", f"- 데이터: {data_label(record)}", "",
           "## 모델이 지금 쓴 설명", "", result["explanation"], ""]
    if result["topics"]:
        out += ["## 최초 실행 기록", ""]
        for t in result["topics"]:
            title, render = parts[t]
            out += [f"**{title}**", "", *render()]
    return "\n".join([*out, "## 이번에 새로 조회한 근거", "", "없음 (최초 실행 기록만 사용)", ""])


def follow_up(run_id: str, question: str, llm: str = "fake") -> dict[str, Any]:
    record = _load(run_id)
    number = len(list(nodes.LOG_DIR.glob(f"{run_id}_followup*.json"))) + 1
    log_id = f"{run_id}_followup{number}"
    state = {"run_id": log_id, "question": question, "scope": record["scope"], "evidence": record["evidence"],
             "plan": record["plan"], "lookups": record["lookups"],
             "report_status": REPORT_STATUS_KO.get(record["status"], record["status"]),
             "template": TEMPLATES[record["request"]["template_code"]], "counters": {"llm_calls": 0}}
    config = {"configurable": {"llm": llm}}
    in_scope, topics, explanation, calls = _explain(state, config, len(record["review_items"]))
    result = {"run_id": run_id, "report_status": record["status"], "question": question, "in_scope": in_scope, "topics": list(dict.fromkeys(topics)),
              "kept": {**record["scope"], "outcomes": [m["outcome"] for m in record["trace"]["metrics"]]},
              "explanation": explanation or NO_EXPLANATION, "explained_by_model": in_scope and explanation is not None,
              "new_lookups": [], "llm": llm_setting(config), "llm_calls": calls}
    result["markdown"] = _markdown(record, result)
    (nodes.LOG_DIR / f"{log_id}.md").write_text(result["markdown"], encoding="utf-8")
    (nodes.LOG_DIR / f"{log_id}.json").write_text(
        json.dumps({k: v for k, v in result.items() if k != "markdown"}, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("run_id")
    p.add_argument("question")
    p.add_argument("--llm", default="fake", choices=["fake", "openai"])
    a = p.parse_args()
    try:
        _load(a.run_id)                          # 기록이나 보고서가 없으면 에러 화면 대신 사유만 알린다
    except ValueError as e:
        p.error(str(e))
    print("\n" + follow_up(a.run_id, a.question, a.llm)["markdown"])


if __name__ == "__main__":
    main()
