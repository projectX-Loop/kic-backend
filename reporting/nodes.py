"""노드 11개 (흐름도 최종본). LLM은 실행 설정으로 가짜·실제를 고르고, 툴이 읽을 데이터는 합성 데이터·JSON 파일 중에서 고른다(source.py).

역할 나눔 (기획서 원칙):
  LLM  = 계획·툴 선택·진행 판단·글쓰기        (planner, executor, progress_judge, replanner, composer)
  코드 = 요청 확인·범위 고정·계산·검사·분기·값 채우기 (understand, plan_checker, report_checker, 이름표 채우기, 한도)
         요청은 양식 코드 + 검증 결과 ID로 오므로(API 명세 POST /reports) 요청 확인에 LLM을 쓰지 않는다.
  사람 = 확정                                 (human_review)
정정(영향 절만 재작성) 기능은 이번 범위에서 뺐다.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from .config import (LOG_DIR, NODE_NAMES, MAX_REPLANS, MAX_TASKS, MAX_TOOL_CALLS_PER_TASK,
                    PLAN_RETRY, REPORT_REWRITE)
from .context import with_deps
from .fakes import TEMPLATES
from .fields import disclosed_page, validation_fields, validation_note
from .tools import NEED_SOURCES, TOOL_SCHEMAS, needs_review
from .llm import LLMFailed, call_json, llm_setting
from .runlog import get_logger, logged_node
from .source import source_for
from .trace import build_trace, to_markdown

TAG = re.compile(r"\{([A-Za-z0-9_]+)(?:\.([a-z_]+))?\}") # 이름표 {참조ID} 또는 검증 결과의 값 하나 {참조ID.이름} (이름은 fields.py)
RAW_NUMBER = re.compile(r"\d[\d,.]*") # LLM이 직접 쓴 숫자 (단위가 없거나 "1,000억"이어도. 펀드 이름·기준일 속 숫자는 검사 때 뺀다)
# 상태 판정·투자 의견은 코드·사람 몫 (LLM이 직접 쓰면 안 됨). "다음과 같습니다" 같은 안내 문장은 걸리지 않게 한다
STATUS_WORDS = re.compile(r"(?<!불)일치|검증 완료|비교 가능|(?<!다음과 )(?<!아래와 )같습니다|동일합니다|동일한 값|차이[가는] 없|차이가 나지 않"
                          r"|정확합니다|문제[가는]? ?없|우수한|양호한|투자를 (?:권|추천)|매수|매도")
BUILTIN_TAGS = {"n_review"} # 코드가 계산해서 채우는 이름표


def _log(state: dict):
    return get_logger(state["run_id"])


def _bump(state: dict, **kw: int) -> dict[str, int]:
    c = dict(state.get("counters", {}))
    for k, v in kw.items():
        c[k] = c.get(k, 0) + v
    return c


# 실패 경로 (실패를 잡아 사유를 남기고 마무리 단계로 보낸다)
def _fail_before(state: dict, node: str, e: LLMFailed) -> dict:
    """실행 전 실패: 쓸 근거가 없으니 보고서 없이 실패 사유만 기록."""
    _log(state).log(node, "error", "fail", f"{e} → 보고서 없이 실패 기록")
    return {"notice": f"{NODE_NAMES[node]} 실패: {e}", "aborted": True,
            "counters": _bump(state, llm_calls=e.attempts)}


def _fail_during(state: dict, node: str, reason: str, plan: list[dict] | None = None, llm_calls: int = 0) -> dict:
    """실행 중 실패: 모은 근거로 작성하고 끝내지 못한 작업은 미완으로 표시."""
    _log(state).log(node, "error", "fail", f"{reason} → 모은 근거로 작성 (미완 표시)")
    plan = [{**t, "status": "failed"} if t["status"] in ("pending", "in_progress") else t
            for t in (plan or state["plan"])]
    return {"plan": plan, "stop_reason": f"{NODE_NAMES[node]} 실패: {reason}", "aborted": True,
            "progress": {"decision": "finish", "reason": reason}, "counters": _bump(state, llm_calls=llm_calls)}


# =================================================================== 1. 대화 시작
@logged_node("start")
def start(state: dict, config: RunnableConfig) -> dict:
    scenario = config["configurable"].get("scenario", "normal")
    _log(state).log("start", "run_start", summary=f"시나리오={scenario} | 양식 {state['request'].get('template_code')} · 검증 {state['request'].get('validation_id')}",
                    data={"request": state["request"], "scenario": scenario})
    return {"status": "running", "notice": None, "stop_reason": None, "aborted": False, "plan_source": None,
            "scope": None, "plan": [], "plan_check": None, "plan_retry": 0,
            "replan_count": 0, "current_task": None, "evidence": {}, "lookups": [], "progress": None, "draft": None,
            "rewrite_count": 0, "check": None, "review_queue": [], "review": None, "review_error": None,
            "counters": {"llm_calls": 0, "tool_calls": 0}}


# =================================================================== 2. 양식·요청 확인 (코드: 필수값·양식·범위 고정)
def _missing_request_fields(req: dict) -> list[str]:
    """요청 필수값 (기획서: 양식 정보 부족 → 작성 보류). 요청 모양은 API 명세 POST /reports를 따른다."""
    missing = []
    if not req.get("template_code"):
        missing.append("양식 코드")
    if not req.get("validation_id"):
        missing.append("검증 결과 ID")
    return missing


@logged_node("understand")
def understand(state: dict, config: RunnableConfig) -> dict:
    """요청을 코드로 확인하고, 검증 결과에서 범위(검증 ID·파일·펀드·기준일)를 고정한다. LLM은 부르지 않는다.

    범위는 이후 계획 검사(펀드·기간)와 툴 인자(검증 ID·파일 ID)에 쓰여, 다른 검증·다른 판본이 섞이지 않게 한다.
    """
    log, req = _log(state), state["request"]
    if missing := _missing_request_fields(req):
        log.log("understand", "check", "fail", f"요청 필수값 없음 {missing} → 작성 보류", {"missing": missing})
        return {"notice": f"정보 부족 — 필요한 정보: {missing}"}
    if req["template_code"] not in TEMPLATES:
        log.log("understand", "check", "fail", f"지원하지 않는 양식 '{req['template_code']}' → 작성 보류")
        return {"notice": f"지원하지 않는 양식: {req['template_code']}"}
    try:
        rows = source_for(config).tools["검증 결과 조회"](validation_id=req["validation_id"])
    except Exception as e:                       # 조회 실패는 실행 전 실패 → 작성 보류로 마무리
        log.log("understand", "check", "fail", f"검증 결과 조회 실패: {type(e).__name__}: {e}")
        return {"notice": f"검증 결과 조회 실패: {type(e).__name__}"}
    if not rows:
        log.log("understand", "check", "fail", f"없는 검증 결과 '{req['validation_id']}' → 작성 보류")
        return {"notice": f"없는 검증 결과: {req['validation_id']}"}
    v, rule = rows[0], TEMPLATES[req["template_code"]]["rule_code"]
    if v["rule_code"] != rule:                   # 다른 지표의 값을 TVPI라고 쓰지 않게
        log.log("understand", "check", "fail", f"양식({rule})과 검증 규칙({v['rule_code']})이 다름 → 작성 보류")
        return {"notice": f"양식과 검증 규칙이 다름: 양식 {rule}, 검증 결과 {v['rule_code']}"}
    scope = {k: v[k] for k in ("validation_id", "file_id", "fund_key", "as_of_date")}
    log.log("understand", "check", summary=f"범위 고정: 검증 {scope['validation_id']} · 파일 {scope['file_id']} · "
                                            f"{scope['fund_key']} · {scope['as_of_date']}", data={"scope": scope})
    return {"spec": {"template_code": req["template_code"]}, "scope": scope,
            "template": TEMPLATES[req["template_code"]]}


# =================================================================== 3. 작업 계획 (LLM)
@logged_node("planner")
def planner(state: dict, config: RunnableConfig) -> dict:
    try:
        out, n = call_json("planner", "plan", state, config, required=("tasks",))
    except LLMFailed as e:
        return _fail_before(state, "planner", e)
    tasks = [{**t, "status": "pending"} for t in out["tasks"]]
    _log(state).log("planner", "check", summary=f"작업 {len(tasks)}개: " + " / ".join(t["goal"] for t in tasks),
                    data={"tasks": tasks})
    return {"plan": tasks, "current_task": None, "plan_source": "planner", "counters": _bump(state, llm_calls=n)}


# =================================================================== 4. 계획 검사 (코드)
# 작업 상태 : pending → in_progress → completed
#   재계획 시 진행 중·남은 작업은 replaced(이력으로 남김), 새 작업이 뒤에 붙는다. 실패는 failed.
def _plan_violations(plan: list[dict], template: dict, scope: dict) -> list[str]:
    """아직 안 한 작업(pending)만 검사한다. 끝난 작업은 다시 보지 않는다. 펀드·기간은 고정한 범위와 같아야 한다."""
    v: list[str] = []
    funds, as_of = [scope["fund_key"]], scope["as_of_date"]
    new = [t for t in plan if t["status"] == "pending"]
    done = {t["id"] for t in plan if t["status"] == "completed"}
    section_ids = {s["id"] for s in template["sections"]}
    if len(new) > MAX_TASKS:
        v.append(f"남은 작업 수 {len(new)}개 > 한도 {MAX_TASKS}개")
    for t in new:
        if bad := [s for s in t["sections"] if s not in section_ids]:
            v.append(f"작업{t['id']}: 양식에 없는 절 {bad}")
        if not t["targets"]:
            v.append(f"작업{t['id']}: 대상 펀드 없음")
        if bad := [f for f in t["targets"] if f not in funds]:
            v.append(f"작업{t['id']}: 범위에 없는 펀드 {bad}")
        if t.get("period") != as_of:
            v.append(f"작업{t['id']}: 범위와 다른 기간 {t.get('period')} (범위 {as_of})")
        # 끝난 작업이나 '앞' 작업에만 의존 → 순환 불가
        if bad := [d for d in t["depends_on"] if d not in done and not (d < t["id"] and d in {x["id"] for x in new})]:
            v.append(f"작업{t['id']}: 끝난 작업·앞 작업이 아닌 것에 의존 {bad}")
    covered = {s for t in plan if t["status"] in ("completed", "pending") for s in t["sections"]}
    if missing := [s["id"] for s in template["sections"] if s["required"] and s["id"] not in covered]:
        v.append(f"필수 절 빠짐 {missing}")
    return v


@logged_node("plan_checker")
def plan_checker(state: dict, config: RunnableConfig) -> dict:
    log = _log(state)
    after_replan = state.get("plan_source") == "replanner"
    v = _plan_violations(state["plan"], state["template"], state["scope"])
    log.log("plan_checker", "check", "fail" if v else "ok",
            ("재계획 " if after_replan else "") + ("; ".join(v) if v else "위반 없음"), {"violations": v, "after_replan": after_replan})
    if not v:
        return {"plan_check": {"ok": True, "violations": [], "next": "executor"}}
    if after_replan:
        # 재계획이 걸리면 처음부터 다시 계획하지 않는다. 모은 근거로 작성하고 남은 작업은 미완으로 표시.
        log.log("plan_checker", "limit_hit", "fail", "재계획이 검사에 걸림 → 지금까지 근거로 작성 (미완 표시)")
        plan = [{**t, "status": "failed"} if t["status"] == "pending" else t for t in state["plan"]]
        return {"plan_check": {"ok": False, "violations": v, "next": "composer"}, "plan": plan,
                "stop_reason": "재계획이 계획 검사를 통과하지 못함"}   # 위반 내용은 LLM이 쓴 값이 섞여 로그에만 남긴다
    if state["plan_retry"] < PLAN_RETRY:
        return {"plan_check": {"ok": False, "violations": v, "next": "planner"},
                "plan_retry": state["plan_retry"] + 1}
    log.log("plan_checker", "limit_hit", "fail", f"계획 재시도 {PLAN_RETRY}회 소진 → 작성 보류 (아직 실행 전이라 쓸 근거 없음)")
    return {"plan_check": {"ok": False, "violations": v, "next": "commit"},
            "notice": "계획 검사 실패: " + "; ".join(v)}


# =================================================================== 5. 실행기 (코드 필수 조회 + LLM 툴 선택 루프)
def _lookup(state: dict, tools: dict, task_id: int, by: str, name: str, args: dict, evidence: dict, lookups: list[dict]) -> dict:
    """툴 하나를 불러 근거(evidence)와 조회 기록(lookups)에 넣는다. 빈 결과와 에러도 기록에 남긴다."""
    # 검증 ID·파일 ID는 LLM이 아니라 코드가 범위 값으로 넣는다 (LLM이 같은 이름을 줘도 범위 값이 이긴다)
    call_args = {**args, **{k: state["scope"][k] for k in TOOL_SCHEMAS[name].get("scope_args", [])}}
    entry = {"task": task_id, "by": by, "tool": name, "args": call_args, "status": "error", "result_ids": []}
    lookups.append(entry)
    who = "필수 조회" if by == "code" else "LLM 선택"
    t0 = time.perf_counter()
    try:
        rows = tools[name](**call_args)
    except Exception as e:                           # 툴 에러로 실행이 죽지 않게
        entry["error"] = f"{type(e).__name__}: {e}"
        _log(state).log("executor", "tool_call", "fail", f"[{who}] {name} 에러: {entry['error']}", dict(entry))
        return entry
    ms = int((time.perf_counter() - t0) * 1000)
    for r in rows:
        # 같은 근거를 여러 작업이 조회할 수 있다. 덮어쓰지 않고 조회한 작업을 모두 남긴다
        owners = evidence.get(r["id"], {}).get("tasks", [])
        evidence[r["id"]] = {**evidence.get(r["id"], {}), **r, "tool": name, "tasks": sorted({*owners, task_id})}
    entry.update(status="found" if rows else "empty", result_ids=[r["id"] for r in rows])
    _log(state).log("executor", "tool_call", summary=f"[{who}] {name}({args}) → {len(rows)}건", data=dict(entry), duration_ms=ms)
    return entry


def _required_lookups(state: dict, tools: dict, task: dict, evidence: dict, lookups: list[dict]) -> list[dict]:
    """작업이 맡은 절에 꼭 필요한 근거(양식의 needs)를 코드가 조회한다. LLM이 빼먹을 수 없다."""
    done = [_lookup(state, tools, task["id"], "code", "검증 결과 조회", {}, evidence, lookups)]
    needs = {n for s in state["template"]["sections"] if s["id"] in task["sections"] for n in s["needs"]}
    if NEED_SOURCES in needs:
        ids = {ev["evidence_id"]: None for ref in done[0]["result_ids"]          # 순서를 지키며 중복만 뺀다
               for inp in evidence[ref]["inputs"] for ev in inp["evidence"]}
        done += [_lookup(state, tools, task["id"], "code", "근거 조회", {"evidence_id": i}, evidence, lookups) for i in ids]
        _mark_unverified(evidence)
    return done


def _mark_unverified(evidence: dict) -> None:
    """검증 결과마다 원문(VALUE 근거)을 찾지 못한 입력값의 역할을 unverified에 적는다 → 근거 미확인 표시·검토 대기."""
    found = {(e["file_id"], e["evidence_id"]) for e in evidence.values() if "raw_text" in e}
    for ref, e in evidence.items():
        if "calculation_status" in e:
            evidence[ref] = {**e, "unverified": [
                i["role"] for i in e["inputs"]
                if not any(ev["role"] == "VALUE" and (e["file_id"], ev["evidence_id"]) in found for ev in i["evidence"])]}


@logged_node("executor")
def executor(state: dict, config: RunnableConfig) -> dict:
    log = _log(state)
    done = {t["id"] for t in state["plan"] if t["status"] == "completed"}
    pending = [i for i, t in enumerate(state["plan"]) if t["status"] == "pending"]
    # 의존하는 작업이 모두 끝난 첫 pending 작업. 없으면 막힌 것 → 실패 경로
    idx = next((i for i in pending if set(state["plan"][i]["depends_on"]) <= done), None)
    if idx is None:
        return _fail_during(state, "executor", "실행할 수 있는 작업 없음 (의존 관계 막힘)")
    task = state["plan"][idx]
    log.log("executor", "check", summary=f"작업{task['id']} 시작: {task['goal']}", data={"task": task})

    # 필수 조회는 코드가 먼저 한다. 그다음 툴 루프: LLM이 툴 하나를 고름 → 코드가 실행 → 결과를 보고 다음 툴 … → 툴을 안 고르면(done) 끝
    plan = [dict(t) for t in state["plan"]]
    plan[idx]["status"] = "in_progress"
    evidence, lookups = dict(state["evidence"]), list(state["lookups"])
    tools = source_for(config).tools
    required = _required_lookups(state, tools, task, evidence, lookups)
    tool_log: list[dict] = []        # 이 작업에서 부른 툴과 결과·에러 (다음 판단 때 LLM에 보여 줌, State엔 안 남김)
    used, llm = 0, 0
    limited = [f"{r['tool']} 툴 에러로 근거 일부 없음" for r in required if r["status"] == "error"]
    # 툴 최대 N번 + 마지막에 "끝"을 듣는 1번 = LLM 최대 N+1번. 안에서 무엇이 바뀌어도 이 횟수에서 반드시 멈춘다
    for _ in range(MAX_TOOL_CALLS_PER_TASK + 1):
        # LLM은 지금까지 모은 근거·툴 기록·쓴 호출 수를 보고 판단한다
        now = {**state, "plan": plan, "current_task": idx, "evidence": evidence, "tool_log": tool_log,
               "counters": _bump(state, llm_calls=llm)}
        try:
            step, n = call_json("executor", "tool_choice", now, config, required=("action",))
        except LLMFailed as e:       # 형식 오류 소진·예산 소진: 여기까지 모은 근거는 살려서 마무리로
            upd = _fail_during(state, "executor", str(e), plan=plan)
            return {**upd, "evidence": evidence, "lookups": lookups,
                    "counters": _bump(state, llm_calls=llm + e.attempts, tool_calls=len(required) + used)}
        llm += n
        if step["action"] != "call":                 # done (또는 알 수 없는 값) → 이 작업의 툴 호출 끝
            log.log("executor", "check", summary=f"작업{task['id']} 툴 호출 끝 ({used}회): {step.get('reason', '')}")
            break
        if used >= MAX_TOOL_CALLS_PER_TASK:
            log.log("executor", "limit_hit", "fail", f"작업{task['id']} 툴 호출 {MAX_TOOL_CALLS_PER_TASK}회 한도 → 여기까지 근거로 진행 (미완 표시)")
            limited.append(f"툴 호출 한도({MAX_TOOL_CALLS_PER_TASK}회)로 근거 일부만 수집")
            break
        used += 1
        name, args = step.get("tool"), step.get("args") or {}
        known = isinstance(name, str) and name in tools
        if not known or not isinstance(args, dict):  # LLM이 이상한 툴 이름·인자를 줘도 죽지 않게 → 에러로 보여 줌
            err = "없는 툴" if not known else "args는 {이름: 값} 형태여야 함"
            log.log("executor", "tool_call", "fail", f"{err}: '{name}'", {"tool": name, "args": args})
            tool_log.append({"tool": name, "args": args, "error": err})
            continue
        res = _lookup(state, tools, task["id"], "llm", name, args, evidence, lookups)
        if res["status"] == "error":                 # 에러는 다음 판단 때 LLM에 보여 준다
            tool_log.append({"tool": name, "args": args, "error": res["error"]})
            limited.append(f"{name} 툴 에러로 근거 일부 없음")
        else:
            tool_log.append({"tool": name, "args": args, "result_ids": res["result_ids"]})

    # 끝났다고 바로 completed로 두지 않는다. 진행 판단이 확정한다 (재계획이면 이 작업도 교체 대상).
    if limited:
        plan[idx]["limited"] = ", ".join(dict.fromkeys(limited))
    return {"plan": plan, "current_task": idx, "evidence": evidence, "lookups": lookups,
            "counters": _bump(state, llm_calls=llm, tool_calls=len(required) + used)}


# =================================================================== 6. 진행 판단 (LLM 판단 + 코드 한도)
@logged_node("progress_judge")
def progress_judge(state: dict, config: RunnableConfig) -> dict:
    log = _log(state)
    try:
        out, n = call_json("progress_judge", "progress", state, config, required=("decision",))
    except LLMFailed as e:
        return _fail_during(state, "progress_judge", str(e), llm_calls=e.attempts)
    decision, reason = out["decision"], out.get("reason", "")
    plan = [dict(t) for t in state["plan"]]
    cur = plan[state["current_task"]]
    stop_reason = state.get("stop_reason")
    if decision not in ("continue", "replan", "finish"):
        decision, reason = "finish", f"알 수 없는 판단 '{decision}' → 종료"
    if decision == "replan" and state["replan_count"] >= MAX_REPLANS:
        log.log("progress_judge", "limit_hit", "fail", f"재계획 {MAX_REPLANS}회 한도 → 지금 작업은 실패로 두고 마무리")
        cur["status"], decision = "failed", "finish"
        stop_reason = f"재계획 한도({MAX_REPLANS}회) 도달"   # stop_reason은 보고서에 실리므로 LLM이 쓴 이유는 로그에만
    elif decision != "replan":
        cur["status"] = "completed"              # replan이면 in_progress 그대로 → 재계획이 교체
    pending = any(t["status"] == "pending" for t in plan)
    if decision == "continue" and not pending:
        decision, reason = "finish", "남은 작업 없음"
    if decision == "finish" and pending and not stop_reason:
        stop_reason = "남은 작업을 두고 종료"
    log.log("progress_judge", "check", summary=f"{decision}: {reason} (작업{cur['id']} → {cur['status']})",
            data={"decision": decision, "task": cur["id"], "task_status": cur["status"], "llm": out})
    return {"plan": plan, "progress": {"decision": decision, "reason": reason}, "stop_reason": stop_reason,
            "counters": _bump(state, llm_calls=n)}


# =================================================================== 7. 재계획 (LLM 새 작업 + 코드 이력 정리)
@logged_node("replanner")
def replanner(state: dict, config: RunnableConfig) -> dict:
    try:
        out, n = call_json("replanner", "replan", state, config, required=("tasks",))
    except LLMFailed as e:
        return _fail_during(state, "replanner", str(e), llm_calls=e.attempts)
    plan = [dict(t) for t in state["plan"]]
    replaced = []
    for t in plan:                               # completed는 그대로, 진행 중·남은 작업은 replaced로 남긴다
        if t["status"] in ("pending", "in_progress"):
            t["status"] = "replaced"
            replaced.append(t["id"])
    next_id = max(t["id"] for t in plan) + 1     # LLM이 준 ID는 참조용, 실제 ID는 이어서 새로 매김
    id_map = {t.get("id", next_id + i): next_id + i for i, t in enumerate(out["tasks"])}
    new = [{**t, "id": next_id + i, "depends_on": [id_map.get(d, d) for d in t.get("depends_on", [])],
            "status": "pending"} for i, t in enumerate(out["tasks"])]
    _log(state).log("replanner", "check",
                    summary=f"재계획 {state['replan_count'] + 1}회째: 교체 {replaced} → 새 작업 {[t['id'] for t in new]}",
                    data={"replaced": replaced, "new_tasks": new})
    return {"plan": plan + new, "replan_count": state["replan_count"] + 1, "plan_source": "replanner",
            "current_task": None, "counters": _bump(state, llm_calls=n)}


# =================================================================== 8. 보고서 작성 (LLM 글 + 코드 이름표 채우기)
def _fmt(e: dict) -> str:
    if "calculation_status" in e:                # 검증 결과 (API 명세 GET /validations 모양)
        f = validation_fields(e)
        return f"공시 {f.get('disclosed', '없음')}, 재계산 {f.get('computed', '없음')} {validation_note(e)}"
    if "raw_text" in e:                          # 원문 근거 (GET /documents/{file_id}/evidence/{id} 모양)
        page = f" p.{e['page']}" if e["page"] else ""
        return f"\"{e['raw_text']}\" [출처 파일 {e['file_id']}{page} {e['locator']}]"
    if "value" in e:
        v = e["value"]
    elif "status" in e:
        v = f"{e['status']}({e['detail']})"
    elif "decision" in e:
        v = f"{e['decision']} — {e['reason']}"
    else:
        v = e["id"]
    src = e.get("source")
    return v + (f" [출처 {src['doc']} p.{src['page']}]" if src else "")


def _cited(text: str) -> set[str]:
    """글에 쓰인 이름표의 참조 ID들."""
    return {ref for ref, _ in TAG.findall(text)}


def _tag_value(ref: str, field: str, evidence: dict, builtins: dict) -> str | None:
    """이름표 하나가 바뀔 글. 모르는 이름표나 값이 없는 칸이면 None."""
    if not field and ref in builtins:
        return str(builtins[ref])
    e = evidence.get(ref)
    if e is None:
        return None
    if field:
        return validation_fields(e).get(field) if "calculation_status" in e else None
    return _fmt(e)


def fill_tags(text: str, evidence: dict, builtins: dict) -> str:
    """이름표를 값으로 바꾸고, 값 이름표로 쓴 검증 결과는 절 끝에 확인 필요·출처 표시를 한 번 붙인다 (LLM이 빠뜨릴 수 없게)."""
    def rep(m: re.Match) -> str:
        v = _tag_value(m.group(1), m.group(2) or "", evidence, builtins)
        return m.group(0) if v is None else v    # 모르는 이름표는 그대로 → 검사에서 걸림
    tags = TAG.findall(text)
    whole = {ref for ref, field in tags if not field}              # {vr_…} 통째 이름표는 표시가 이미 들어 있다
    quoted = any("raw_text" in evidence.get(ref, {}) for ref, _ in tags)   # 원문 인용에 이미 출처가 붙는다
    notes = [validation_note(evidence[ref], with_reason=(ref, "reason") not in tags, with_source=not quoted)
             for ref in sorted({r for r, f in tags if f} - whole) if "calculation_status" in evidence.get(ref, {})]
    return " ".join([TAG.sub(rep, text), *notes])


def _review_items(evidence: dict) -> list[dict]:
    """담당자가 확인할 항목: 판정이 보류·불일치이거나 원문을 찾지 못한 값이 있는 검증 결과. 승인해도 기록에서 지우지 않는다."""
    return [{"id": e["id"], "validation_id": e["validation_id"], "file_id": e["file_id"], "outcome": e["outcome"],
             "reason_code": e.get("reason_code"), "reason": e.get("reason"), "unverified": e.get("unverified", []), "page": disclosed_page(e)}
            for e in evidence.values() if needs_review(e)]


@logged_node("composer")
def composer(state: dict, config: RunnableConfig) -> dict:
    queue, incomplete = _review_items(state["evidence"]), _incomplete(state)
    try:   # 마무리 단계라 전체 예산에서 뺀다 (예산이 바닥나도 모은 근거로 보고서는 써야 함)
        out, n = call_json("composer", "compose", state, config, required=("sections",), budgeted=False)
    except LLMFailed as e:
        _log(state).log("composer", "error", "fail", f"{e} → 자동 양식으로 작성")
        return {"draft": _fallback_draft(state, incomplete), "review_queue": queue,
                "counters": _bump(state, llm_calls=e.attempts)}
    raw = out["sections"]
    filled = {k: fill_tags(v, state["evidence"], {"n_review": len(queue)}) for k, v in raw.items()}
    if incomplete:                               # 미완 표시는 코드가 붙인다 (LLM 글 아님)
        filled["incomplete"] = _incomplete_text(incomplete, state)
    _log(state).log("composer", "check",
                    summary=f"초안 {len(raw)}개 절, 검토 대기 {len(queue)}건, 미완 {len(incomplete)}건",
                    data={"sections": sorted(raw), "review_ids": [q["id"] for q in queue],
                          "incomplete": [t["id"] for t in incomplete]})
    return {"draft": {"raw": raw, "filled": filled, "refs": _section_refs(raw, state["evidence"]), "fallback": False,
                      "incomplete": incomplete},
            "review_queue": queue, "counters": _bump(state, llm_calls=n)}


def _reference(e: dict) -> dict:
    """근거 행 → 절 인용 (API 명세 보고서 판본 조회의 references). 검증 인용 또는 원문 근거 직접 인용 중 하나."""
    if "calculation_status" in e:
        return {"file_id": e["file_id"], "validation_id": e["validation_id"]}
    return {"file_id": e["file_id"], "evidence_id": e["evidence_id"], "quoted_text": e["raw_text"]}


def _section_refs(raw: dict, evidence: dict) -> dict[str, list[dict]]:
    """절마다 인용 목록 (= DB의 section_reference). 모르는 이름표는 빼고, 보고서 검사에서 걸린다."""
    return {sec: [_reference(evidence[t]) for t in sorted(_cited(text)) if t in evidence]
            for sec, text in raw.items()}


def _incomplete(state: dict) -> list[dict]:
    """끝내지 못한 작업 + 툴 한도로 근거를 일부만 모은 작업 (replaced는 대체됐으니 제외)."""
    return [{"id": t["id"], "goal": t["goal"], "sections": t["sections"], "status": t["status"],
             "why": t.get("limited", "")}
            for t in state["plan"]
            if t["status"] in ("pending", "in_progress", "failed") or (t["status"] == "completed" and t.get("limited"))]


def _incomplete_text(incomplete: list[dict], state: dict) -> str:
    """미완 안내. 보고서 검사를 거치지 않으므로 LLM이 쓴 글(작업 목표·판단 이유)은 넣지 않고 절 이름과 코드가 정한 사유만 쓴다."""
    titles = {s["id"]: s["title"] for s in state["template"]["sections"]}
    parts = [f"작업{t['id']} " + "·".join(titles.get(s, s) for s in t["sections"])
             + (f"({t['why']})" if t["why"] else "") for t in incomplete]
    stop_reason = state.get("stop_reason")
    return "[미완] " + "; ".join(parts) + (f" — {stop_reason}" if stop_reason else "")


# =================================================================== 9. 보고서 검사 (코드)
def _missing_citations(state: dict, raw: dict) -> list[str]:
    """꼭 있어야 할 검증 결과 인용이 빠졌는지. 근거를 못 모은 미완 절은 인용할 게 없을 수 있어 뺀다."""
    unfinished = {s for t in state["draft"].get("incomplete", []) for s in t["sections"]}
    validations = {k: validation_fields(e) for k, e in state["evidence"].items() if "calculation_status" in e}
    v = []
    for s in state["template"]["sections"]:
        if not s.get("must_show") or s["id"] in unfinished:
            continue
        tags = TAG.findall(raw.get(s["id"], ""))
        if not validations.keys() & {ref for ref, _ in tags}:
            v.append(f"{s['id']}: 검증 결과 이름표 없음")
            continue
        # 있는 값은 꼭 보여야 한다 ({vr_…} 통째 이름표면 공시·재계산이 다 들어 있다)
        v += [f"{s['id']}: 꼭 있어야 할 값 없음 {{{k}.{name}}}" for k, have in validations.items() for name in s["must_show"]
              if name in have and (k, name) not in tags and (k, "") not in tags]
    cited = {ref for text in raw.values() for ref in _cited(text)}
    v += [f"검토 대기 항목이 본문에 없음 {{{k}}}" for k, e in state["evidence"].items() if needs_review(e) and k not in cited]
    return v


def _report_violations(state: dict) -> list[str]:
    raw = state["draft"]["raw"]
    required = [s["id"] for s in state["template"]["sections"] if s["required"]]
    v = [f"필수 절 빠짐 '{s}'" for s in required if not raw.get(s, "").strip()]
    sections = {s["id"] for s in state["template"]["sections"]}
    v += [f"양식에 없는 절 '{s}'" for s in raw if s not in sections]   # 절 인용이 없는 절을 가리키지 않게
    v += _missing_citations(state, raw)
    for sec, text in raw.items():
        v += text_violations(sec, text, state["evidence"], state["scope"])
    return v


def _says_mismatch(e: dict) -> bool:
    return "calculation_status" in e and (e["outcome"] == "mismatch" or "불일치" in (e.get("reason") or ""))


def text_violations(where: str, text: str, evidence: dict, scope: dict) -> list[str]:
    """LLM이 쓴 글 하나의 이름표·숫자·판정 표현 검사 (보고서 절과 후속 요청 답변이 같이 쓴다)."""
    v, builtins = [], dict.fromkeys(BUILTIN_TAGS, 0)
    if unknown := [f"{ref}.{f}" if f else ref for ref, f in TAG.findall(text)
                   if _tag_value(ref, f, evidence, builtins) is None]:
        v.append(f"{where}: 모르는 이름표이거나 값이 없음 {unknown}")
    plain = TAG.sub("", text)
    for name in filter(None, (scope["fund_key"], scope.get("as_of_date"))):
        plain = plain.replace(name, "")
    if nums := [m.group(0) for m in RAW_NUMBER.finditer(plain)]:
        v.append(f"{where}: 이름표 없이 쓴 숫자 {nums}")
    words = STATUS_WORDS.findall(plain)
    if "불일치" in plain and not any(_says_mismatch(e) for e in evidence.values()):
        words.append("불일치")                   # 판정이나 사유가 불일치일 때만 쓸 수 있다
    if words:
        v.append(f"{where}: 판정·의견 표현 {words}")
    return v


def _fallback_draft(state: dict, incomplete: list[dict]) -> dict:
    """재작성도 실패하면 코드가 정해진 양식으로 근거만 나열한다."""
    filled, refs = {}, {}
    for s in state["template"]["sections"]:
        # 앞 작업이 모은 근거를 다시 조회하지 않고 쓰는 절도 있어, 의존 작업의 근거까지 넣는다
        tasks = {i for t in state["plan"] if s["id"] in t["sections"] for i in with_deps(state["plan"], t["id"])}
        used = [e for e in state["evidence"].values() if tasks & set(e["tasks"])]
        filled[s["id"]] = f"[자동 양식] {s['title']}: " + ("; ".join(_fmt(e) for e in used) or "근거 없음")
        refs[s["id"]] = [_reference(e) for e in sorted(used, key=lambda e: e["id"])]
    if incomplete:
        filled["incomplete"] = _incomplete_text(incomplete, state)
    return {"raw": {}, "filled": filled, "refs": refs, "fallback": True, "incomplete": incomplete}


@logged_node("report_checker")
def report_checker(state: dict, config: RunnableConfig) -> dict:
    log = _log(state)
    if state["draft"]["fallback"]:                 # 코드가 만든 자동 양식은 검사할 LLM 글이 없다
        log.log("report_checker", "check", summary="자동 양식 → 검사 생략")
        return {"check": {"ok": True, "violations": [], "next": "human_review"}, "status": "waiting_review"}
    v = _report_violations(state)
    log.log("report_checker", "check", "fail" if v else "ok", "; ".join(v) if v else "위반 없음", {"violations": v})
    after, status = "human_review", "waiting_review"   # 기획서: 초안은 항상 담당자 확인으로 넘긴다
    if not v:
        return {"check": {"ok": True, "violations": [], "next": after}, "status": status}
    if state["rewrite_count"] < REPORT_REWRITE:
        return {"check": {"ok": False, "violations": v, "next": "composer"}, "rewrite_count": state["rewrite_count"] + 1}
    log.log("report_checker", "limit_hit", "fail", f"재작성 {REPORT_REWRITE}회 소진 → 자동 양식으로 대체")
    return {"check": {"ok": False, "violations": v, "next": after}, "status": status,
            "draft": _fallback_draft(state, state["draft"].get("incomplete", []))}


# =================================================================== 10. 담당자 확인 (사람, interrupt)
def _review_error(resp: Any) -> str | None:
    if not isinstance(resp, dict):
        return "응답은 {action, reason, reviewer} 형태여야 함"
    if resp.get("action") not in ("approve", "reject"):
        return f"action은 approve 또는 reject (받은 값: {resp.get('action')!r})"
    if resp["action"] == "reject" and not resp.get("reason"):
        return "반려는 사유가 필요함"
    return None


@logged_node("human_review")
def human_review(state: dict, config: RunnableConfig) -> dict:
    log = _log(state)
    payload = {
        "run_id": state["run_id"],
        "items": state["review_queue"],          # 검토 대기 항목 (근거·출처 포함) → 화면에서 강조
        "incomplete": state["draft"].get("incomplete", []),   # 미완 작업 → 화면에서 강조
        "draft": state["draft"]["filled"],
        "error": state.get("review_error"),      # 직전 응답이 잘못됐으면 이유를 같이 보여줌
        "expected": {"action": "approve | reject", "reason": "반려 시 필수", "reviewer": "이름"},
    }
    resp = interrupt(payload)                    # 여기서 멈추고, 재개되면 이 노드를 처음부터 다시 실행
    if err := _review_error(resp):
        log.log("human_review", "check", "fail", f"잘못된 응답 → 다시 요청: {err}", {"response": resp})
        return {"review": None, "review_error": err}
    log.log("human_review", "check", summary=f"{resp['action']} by {resp.get('reviewer', '?')}", data={"response": resp})
    return {"review": resp, "review_error": None}


# =================================================================== 11. 기록 확정 (코드)
def _draft_tags(state: dict) -> dict[str, list[tuple[str, str]]]:
    """절마다 쓰인 이름표 (참조 ID, 값 이름). 자동 양식은 LLM 글이 없어 절 인용에서 만든다."""
    draft = state["draft"]
    if not draft["fallback"]:
        return {sec: TAG.findall(text) for sec, text in draft["raw"].items()}
    return {sec: [(f"vr_{r['validation_id']}" if "validation_id" in r else f"ev_{r['evidence_id']}", "") for r in refs]
            for sec, refs in draft["refs"].items()}


@logged_node("commit")
def commit(state: dict, config: RunnableConfig) -> dict:
    if state.get("notice"):
        # 작성 보류(정보 부족·지원 안 하는 양식·없는 검증 결과) 또는 실행 전 실패: 보고서 없이 사유만 기록
        status = "failed" if state.get("aborted") else "held"
    elif state.get("review") and state["review"]["action"] == "reject":
        status = "rejected"
    elif state["draft"].get("incomplete"):
        status = "partial"                       # 한도·재계획 실패로 일부만 작성
    else:
        status = "completed"
    record = {
        "run_id": state["run_id"], "status": status, "request": state["request"], "scope": state["scope"],
        "notice": state.get("notice"),
        "report": (state.get("draft") or {}).get("filled"), "fallback": (state.get("draft") or {}).get("fallback"),
        "section_refs": (state.get("draft") or {}).get("refs", {}),   # 절 → 인용 (검증 인용·직접 인용, DB section_reference로)
        "incomplete": (state.get("draft") or {}).get("incomplete", []), "stop_reason": state.get("stop_reason"),
        "review_items": state["review_queue"],   # 승인해도 보류·불일치 기록은 지우지 않는다
        "review": state.get("review"), "plan": state["plan"], "lookups": state["lookups"],
        "evidence": state["evidence"],           # 툴이 돌려준 원본. 후속 요청은 다시 조회하지 않고 이걸로 답한다
        "counters": state["counters"],
        "synthetic": source_for(config).synthetic,
        "llm": llm_setting(config),
    }
    if state.get("draft"):                       # 보고서가 있으면 값 → 계산 → 원문을 따라갈 추적 기록도 남긴다
        record["trace"] = build_trace(_draft_tags(state), state["evidence"])
        titles = {s["id"]: s["title"] for s in state["template"]["sections"]}
        (LOG_DIR / f"{state['run_id']}_trace.md").write_text(to_markdown(record, titles), encoding="utf-8")
    path = LOG_DIR / f"{state['run_id']}_report.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    c = state["counters"]
    _log(state).log("commit", "run_end", summary=f"상태={status} | LLM {c['llm_calls']}회 · 툴 {c['tool_calls']}회 | {path.name}",
                    data={"status": status, **c, "report_file": path.name})
    return {"status": status}


NODES = {
    "start": start, "understand": understand, "planner": planner, "plan_checker": plan_checker,
    "executor": executor, "progress_judge": progress_judge, "replanner": replanner,
    "composer": composer, "report_checker": report_checker, "human_review": human_review, "commit": commit,
}
