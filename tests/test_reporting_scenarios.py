"""보고서 작성 에이전트 시나리오 테스트.

합성 데이터와 가짜 LLM으로 그래프 갈림길을 하나씩 실행하고 최종 상태를 확인한다.
DB 연결과 실제 LLM 호출은 없다. `reporting` extra(LangGraph)가 없으면 건너뛴다.
"""
import json

import pytest

pytest.importorskip("langgraph")

from reporting import nodes, runlog  # noqa: E402
from reporting.fakes import TEMPLATES, TOOLS, VALIDATIONS  # noqa: E402
from reporting.context import build_composer_context  # noqa: E402
from reporting.fields import validation_fields  # noqa: E402
from reporting.run import SCENARIOS, run  # noqa: E402
from reporting.tools import needs_review  # noqa: E402

EXPECTED_STATUS = {
    "normal": "completed",
    "no_issue": "completed",
    "correction": "completed",
    "missing_input": "completed",
    "no_disclosed": "completed",
    "mismatch": "completed",
    "period_mismatch": "completed",
    "unverified": "completed",
    "missing_info": "held",
    "unsupported_template": "held",
    "json_retry": "completed",
    "plan_retry": "completed",
    "plan_fail": "held",
    "replan": "completed",
    "replan_fail": "partial",
    "tool_limit": "partial",
    "rewrite": "completed",
    "reject": "rejected",
    "review_retry": "completed",
    "llm_fail": "failed",
    "tool_error": "partial",
    "budget": "partial",
    "wrong_period": "completed",
    "cycle": "completed",
}


@pytest.fixture(autouse=True)
def _log_to_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(runlog, "LOG_DIR", tmp_path)
    monkeypatch.setattr(nodes, "LOG_DIR", tmp_path)


def _record(tmp_path, scenario: str) -> dict:
    """시나리오를 한 번 실행하고 최종 기록(*_report.json)을 읽는다."""
    run(scenario)
    [path] = tmp_path.glob("*_report.json")
    return json.loads(path.read_text(encoding="utf-8"))


def test_every_scenario_has_expected_status() -> None:
    assert set(EXPECTED_STATUS) == set(SCENARIOS)


@pytest.mark.parametrize(("scenario", "expected"), EXPECTED_STATUS.items())
def test_scenario_final_status(scenario: str, expected: str) -> None:
    assert run(scenario) == expected


def test_held_validation_needs_review(tmp_path) -> None:
    rec = _record(tmp_path, "normal")
    assert [(i["validation_id"], i["outcome"], i["reason_code"]) for i in rec["review_items"]] == [
        ("10", "held", "COMPARISON_POLICY_PENDING")]
    assert "확인 필요" in rec["report"]["performance"]


def test_matched_validation_has_no_review_item(tmp_path) -> None:
    rec = _record(tmp_path, "no_issue")
    assert rec["review_items"] == []
    assert "확인 필요" not in rec["report"]["performance"]


def test_needs_review_by_outcome() -> None:
    row = {"calculation_status": "computed"}
    assert [needs_review({**row, "outcome": o}) for o in ("held", "mismatch", "match", None)] == [True, True, False, True]
    assert not needs_review({"outcome": "held"})   # 검증 결과 행이 아니면(근거 행 등) 대상 아님


def test_section_references_split_by_kind(tmp_path) -> None:
    rec = _record(tmp_path, "normal")
    assert rec["section_refs"]["performance"] == [
        {"file_id": "1", "evidence_id": "105", "quoted_text": "1.30x"},
        {"file_id": "1", "validation_id": "10"}]
    assert rec["section_refs"]["issues"] == [{"file_id": "1", "validation_id": "10"}]


@pytest.mark.parametrize("scenario", [s for s, st in EXPECTED_STATUS.items() if st not in ("held", "failed")])
def test_section_references_follow_erd(tmp_path, scenario: str) -> None:
    """절 인용은 검증 인용·직접 인용 중 하나만, 직접 인용만 원문을 갖고, 모두 같은 판본(파일)이다."""
    rec = _record(tmp_path, scenario)
    file_id = VALIDATIONS[rec["request"]["validation_id"]]["file_id"]
    refs = [r for rs in rec["section_refs"].values() for r in rs]
    assert refs
    for r in refs:
        assert ("validation_id" in r) != ("evidence_id" in r)
        assert ("quoted_text" in r) == ("evidence_id" in r)
        assert r["file_id"] == file_id


def _checked(raw: dict, incomplete: list | None = None, validation_id: str = "10") -> list[str]:
    """검증 결과 하나를 모은 상태에서 LLM 글(raw)을 보고서 검사에 넣는다."""
    [row] = TOOLS["검증 결과 조회"](validation_id=validation_id)
    return nodes._report_violations({"draft": {"raw": raw, "incomplete": incomplete or []}, "scope": {"fund_key": row["fund_key"]},
                                     "template": TEMPLATES["tvpi"], "evidence": {row["id"]: row}})


def test_report_check_rejects_section_outside_template() -> None:
    assert _checked({"performance": "{vr_10}", "issues": "b", "extra": "c"}) == ["양식에 없는 절 'extra'"]


def test_report_check_requires_validation_citation() -> None:
    assert _checked({"performance": "성과입니다.", "issues": "{vr_10}"}) == ["performance: 검증 결과 이름표 없음"]
    assert _checked({"performance": "성과입니다.", "issues": "검토 항목입니다."}) == [
        "performance: 검증 결과 이름표 없음", "검토 대기 항목이 본문에 없음 {vr_10}"]
    # 판정 일치면 검토 대기 항목이 아니라서 issues에 없어도 된다
    assert _checked({"performance": "{vr_12}", "issues": "{n_review}건입니다."}, validation_id="12") == []
    # 근거를 못 모은 미완 절은 근거 부족이라고만 써도 된다
    assert _checked({"performance": "근거가 부족합니다.", "issues": "{vr_10}"}, [{"sections": ["performance"]}]) == []


def _row(validation_id: str, **change) -> dict:
    [row] = TOOLS["검증 결과 조회"](validation_id=validation_id)
    return {**row, **change}


def test_validation_fields_show_values_with_units_and_skip_missing() -> None:
    f = validation_fields(_row("10"))
    assert (f["disclosed"], f["computed"], f["contributed"], f["basis"]) == ("1.30배", "1.30배", "$100.0(USD 백만)", "수수료 차감 후")
    missing = validation_fields(_row("13"))
    assert not {"computed", "difference", "distributed", "residual"} & missing.keys()
    assert missing["reason"] == "누적 분배액과 잔존가치 누락"
    assert not {"reason", "action"} & validation_fields(_row("12")).keys()     # 일치면 확인할 것이 없다
    assert validation_fields(_row("15"))["reason"] == "공시값과 재계산값 불일치"


def test_note_is_added_by_code_once_per_section() -> None:
    evidence = {"vr_10": _row("10")}
    text = nodes.fill_tags("공시 {vr_10.disclosed}, 재계산 {vr_10.computed}입니다.", evidence, {})
    assert text == "공시 1.30배, 재계산 1.30배입니다. [확인 필요: 허용오차·반올림 정책 미정으로 판정 보류] [출처 파일 1 p.1]"
    assert nodes.fill_tags("사유는 {vr_10.reason}입니다.", evidence, {}).endswith("입니다. [확인 필요] [출처 파일 1 p.1]")
    [quote] = TOOLS["근거 조회"](file_id="1", evidence_id="105")     # 원문 인용에 출처가 있으면 표시에서는 뺀다
    both = nodes.fill_tags("공시 {vr_10.disclosed}, 원문 {ev_105}", {**evidence, "ev_105": quote}, {})
    assert both.count("[출처") == 1 and "확인 필요" in both
    assert nodes.fill_tags("결과는 {vr_10}", evidence, {}).count("확인 필요") == 1


def test_report_check_requires_available_values() -> None:
    assert _checked({"performance": "{vr_10.disclosed}", "issues": "b"}) == ["performance: 꼭 있어야 할 값 없음 {vr_10.computed}"]
    assert _checked({"performance": "{vr_13.disclosed}", "issues": "b"}, validation_id="13") == []   # 없는 값은 요구하지 않는다
    assert _checked({"performance": "{vr_13.disclosed} {vr_13.computed}", "issues": "b"}, validation_id="13") == [
        "performance: 모르는 이름표이거나 값이 없음 ['vr_13.computed']"]


def test_composer_gets_value_names_but_no_values() -> None:
    state = {"template": TEMPLATES["tvpi"], "plan": [], "evidence": {"vr_13": {**_row("13"), "tasks": [1]}}}
    ctx = build_composer_context(state)
    [ref] = ctx["evidence_refs"]
    assert "disclosed" in ref["fields"] and ref["missing"] == ["computed", "difference", "distributed", "residual"]
    assert "1.40" not in json.dumps(ctx, ensure_ascii=False) and "$100.0" not in json.dumps(ctx, ensure_ascii=False)


def test_ask_shows_report_text_before_decision(monkeypatch, capsys) -> None:
    monkeypatch.setattr("builtins.input", lambda _: "approve")
    assert run("normal", ask=True) == "completed"
    shown = capsys.readouterr().out.split("── 담당자 확인 ──")[1]
    assert "[TVPI 성과]" in shown and "공시 1.30배" in shown and "[검토 필요 항목]" in shown


@pytest.mark.parametrize("number", ["1.30배", "1.30", "1,000억", "14.2%", "3건"])
def test_report_check_rejects_raw_numbers(number: str) -> None:
    [violation] = _checked({"performance": f"{{vr_10}} {number}", "issues": "{vr_10}"})
    assert violation.startswith("performance: 이름표 없이 쓴 숫자")


def test_report_check_allows_numbers_in_fund_name_and_date() -> None:
    [row] = TOOLS["검증 결과 조회"](validation_id="10")
    state = {"draft": {"raw": {"performance": "Fund 2006의 2026-03-31 기준 {vr_10}", "issues": "{vr_10}"}},
             "scope": {"fund_key": "Fund 2006", "as_of_date": "2026-03-31"},
             "template": TEMPLATES["tvpi"], "evidence": {"vr_10": row}}
    assert nodes._report_violations(state) == []


def test_fallback_uses_evidence_from_dependency() -> None:
    """검토 항목 작업이 앞 작업의 검증 결과를 다시 조회하지 않아도 자동 양식에 근거가 나온다."""
    [row] = TOOLS["검증 결과 조회"](validation_id="10")
    plan = [{"id": 1, "sections": ["performance"], "depends_on": []}, {"id": 2, "sections": ["issues"], "depends_on": [1]}]
    draft = nodes._fallback_draft({"template": TEMPLATES["tvpi"], "plan": plan, "evidence": {"vr_10": {**row, "tasks": [1]}}}, [])
    assert "확인 필요" in draft["filled"]["issues"]
    assert draft["refs"]["issues"] == [{"file_id": "1", "validation_id": "10"}]


def test_fallback_keeps_evidence_shared_by_tasks(monkeypatch, tmp_path) -> None:
    """의존 관계가 없는 두 작업이 같은 검증 결과를 조회해도 자동 양식의 두 절에 모두 나온다."""
    real = nodes.call_json

    def compose_fails(node, purpose, state, config, **kw):
        if purpose == "compose":
            raise nodes.LLMFailed("작성 실패", 1)
        return real(node, purpose, state, config, **kw)

    monkeypatch.setattr(nodes, "call_json", compose_fails)
    rec = _record(tmp_path, "normal")
    assert rec["fallback"]
    for section in ("performance", "issues"):
        assert "재계산 1.30배 [확인 필요" in rec["report"][section]
        assert {"file_id": "1", "validation_id": "10"} in rec["section_refs"][section]


def _patch_llm(monkeypatch, purpose: str, reply: dict) -> None:
    """목적 하나의 LLM 응답만 바꾼다. 나머지는 시나리오의 가짜 응답 그대로."""
    real = nodes.call_json
    monkeypatch.setattr(nodes, "call_json", lambda node, p, state, config, **kw: (
        (reply, 1) if p == purpose else real(node, p, state, config, **kw)))


def test_required_evidence_is_fetched_even_if_llm_calls_no_tool(monkeypatch, tmp_path) -> None:
    _patch_llm(monkeypatch, "tool_choice", {"action": "done", "reason": "조회 안 함"})
    rec = _record(tmp_path, "normal")
    assert rec["status"] == "completed" and "재계산 1.30배" in rec["report"]["performance"]
    first = [x for x in rec["lookups"] if x["task"] == 1]
    assert {x["by"] for x in rec["lookups"]} == {"code"} and {x["status"] for x in first} == {"found"}
    assert [i for x in first for i in x["result_ids"]] == ["vr_10", "ev_101", "ev_103", "ev_102", "ev_104", "ev_105"]


def test_failed_required_lookup_is_recorded_and_marked_incomplete(monkeypatch, tmp_path) -> None:
    def broken(**_):
        raise TimeoutError("연결 끊김")

    _patch_llm(monkeypatch, "tool_choice", {"action": "done", "reason": "조회 안 함"})
    monkeypatch.setitem(TOOLS, "근거 조회", broken)
    rec = _record(tmp_path, "normal")
    assert rec["status"] == "partial" and "[미완] 작업1" in rec["report"]["incomplete"]
    assert [x["status"] for x in rec["lookups"] if x["tool"] == "근거 조회"] == ["error"] * 5


def test_missing_source_is_marked_apart_from_mismatch(monkeypatch, tmp_path) -> None:
    """판정이 일치여도 원문을 찾지 못한 값은 근거 미확인으로 표시하고 담당자에게 올린다. 불일치 표시와 섞지 않는다."""
    _patch_llm(monkeypatch, "tool_choice", {"action": "done", "reason": "조회 안 함"})
    rec = _record(tmp_path, "unverified")
    assert "[근거 미확인: 잔존가치]" in rec["report"]["performance"]
    assert "확인 필요" not in rec["report"]["performance"]
    assert "원문 근거 미확인" in rec["report"]["issues"]
    assert [(i["outcome"], i["unverified"]) for i in rec["review_items"]] == [("match", ["residual"])]
    assert [x["args"]["evidence_id"] for x in rec["lookups"] if x["status"] == "empty"] == ["804"]


def test_mismatch_and_missing_source_are_both_shown() -> None:
    evidence = {"vr_15": _row("15", unverified=["residual"])}
    text = nodes.fill_tags("공시 {vr_15.disclosed}", evidence, {})
    assert "[확인 필요: 공시값과 재계산값 불일치] [근거 미확인: 잔존가치]" in text


def test_trace_links_report_value_to_calculation_and_source(tmp_path) -> None:
    rec = _record(tmp_path, "mismatch")
    shown = {v["name"]: v["shown"] for v in rec["trace"]["report_values"] if v["section"] == "performance"}
    assert (shown["공시 TVPI"], shown["재계산 TVPI"]) == ("1.62배", "1.58배")
    [m] = rec["trace"]["metrics"]
    assert m["formula_with_values"] == "(60,000,000 + 98,000,000) ÷ 100,000,000 = 1.58"
    residual = next(i for i in m["inputs"] if i["role"] == "residual")
    assert [(s["file_id"], s["page"], s["raw_text"]) for s in residual["sources"]] == [("6", 1, "$98.0"), ("6", 1, "USD in millions")]
    [path] = tmp_path.glob("*_trace.md")
    text = path.read_text(encoding="utf-8")
    assert "합성 데이터" in text and "판정: **불일치**" in text and "원문 \"1.62x\"" in text


def test_trace_shows_missing_source_and_missing_calculation(tmp_path) -> None:
    run("unverified")
    [path] = tmp_path.glob("*_trace.md")
    assert "Net Asset Value · **근거 미확인**" in path.read_text(encoding="utf-8")
    path.unlink()
    run("missing_input")
    [path] = tmp_path.glob("*_trace.md")
    assert "계산: 하지 못함" in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("scenario", EXPECTED_STATUS)
def test_trace_exists_only_with_a_report(tmp_path, scenario: str) -> None:
    rec = _record(tmp_path, scenario)
    assert len(list(tmp_path.glob("*_trace.md"))) == ("trace" in rec) == bool(rec["report"])


def test_incomplete_notice_has_no_llm_text(monkeypatch, tmp_path) -> None:
    """미완 안내는 보고서 검사를 거치지 않으므로 LLM이 쓴 목표·이유가 보고서에 실리면 안 된다."""
    real = nodes.call_json

    def finish_early(node, purpose, state, config, **kw):
        out, n = real(node, purpose, state, config, **kw)
        if purpose == "plan":
            out = {"tasks": [{**t, "goal": "LLM 목표 9.99배"} for t in out["tasks"]]}
        if purpose == "progress":
            out = {"decision": "finish", "reason": "LLM 이유 9.99배"}
        return out, n

    monkeypatch.setattr(nodes, "call_json", finish_early)
    rec = _record(tmp_path, "normal")
    assert rec["status"] == "partial"
    assert rec["report"]["incomplete"] == "[미완] 작업2 검토 필요 항목 — 남은 작업을 두고 종료"
    assert "9.99" not in "".join(rec["report"].values())


def test_original_and_correction_do_not_mix(tmp_path) -> None:
    """최초(검증 10, 파일 1)와 정정(검증 11, 파일 2) 보고서는 각자 자기 판본의 값·근거만 쓴다."""
    for scenario, file_id, value, other in (("normal", "1", "1.30", "1.35"), ("correction", "2", "1.35", "1.30")):
        for p in tmp_path.glob("*_report.json"):
            p.unlink()
        rec = _record(tmp_path, scenario)
        text = " ".join(rec["report"].values())
        assert f"{value}배" in text and f"{value}x" in text and other not in text
        refs = [r for rs in rec["section_refs"].values() for r in rs]
        assert {r["file_id"] for r in refs} == {file_id}
        assert [(i["validation_id"], i["file_id"]) for i in rec["review_items"]] == [
            (rec["request"]["validation_id"], file_id)]


def test_runs_in_the_same_second_keep_separate_records(tmp_path) -> None:
    for _ in range(3):
        run("normal")
    assert len(list(tmp_path.glob("*_report.json"))) == len(list(tmp_path.glob("*_trace.md"))) == 3


@pytest.mark.parametrize(("text", "rejected"), [
    ("공시값과 재계산값은 같습니다.", True), ("두 값은 동일합니다.", True), ("차이가 없습니다.", True),
    ("값이 정확합니다.", True), ("투자를 권합니다.", True), ("공시값과 재계산값이 불일치합니다.", True),
    ("사유는 다음과 같습니다.", False), ("재계산값에서 공시값을 뺀 차이는 {vr_1.difference}입니다.", False),
])
def test_report_check_rejects_judgment_and_opinion(text: str, rejected: bool) -> None:
    row = {"calculation_status": "computed", "outcome": "held", "reason": "정책 미정", "difference": "0.00"}
    scope = {"fund_key": "Synthetic Fund", "as_of_date": "2026-03-31"}
    assert bool(nodes.text_violations("x", text, {"vr_1": row}, scope)) == rejected


def test_mismatch_can_be_written_only_when_judged_so() -> None:
    row = {"calculation_status": "computed", "outcome": "mismatch", "reason": None}
    scope = {"fund_key": "Synthetic Fund", "as_of_date": "2026-03-31"}
    assert not nodes.text_violations("x", "공시값과 재계산값의 불일치로 확인이 필요합니다.", {"vr_1": row}, scope)
