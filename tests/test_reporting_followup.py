"""후속 요청 테스트. 가짜 LLM과 합성 데이터만 쓴다."""
import json

import pytest

pytest.importorskip("langgraph")

from reporting import followup, nodes, runlog  # noqa: E402
from reporting.context import build_followup_context  # noqa: E402
from reporting.fakes import TOOLS  # noqa: E402
from reporting.followup import follow_up  # noqa: E402
from reporting.llm import LLMFailed  # noqa: E402
from reporting.run import run  # noqa: E402

QUESTION = "앞서 작성한 보고서의 펀드와 기준일을 유지하고 해당 지표의 계산 입력과 원문 위치를 보여 주세요."


@pytest.fixture(autouse=True)
def _log_to_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(runlog, "LOG_DIR", tmp_path)
    monkeypatch.setattr(nodes, "LOG_DIR", tmp_path)


def _report(tmp_path, scenario: str) -> str:
    run(scenario)
    [path] = tmp_path.glob("*_report.json")
    return json.loads(path.read_text(encoding="utf-8"))["run_id"]


def _replies(monkeypatch, *answers) -> None:
    queue = list(answers)

    def call(*_, **__):
        a = queue.pop(0)
        if isinstance(a, Exception):
            raise a
        return a, 1

    monkeypatch.setattr(followup, "call_json", call)


def _answer(text: str, in_scope: bool = True) -> dict:
    return {"in_scope": in_scope, "topics": ["calculation"], "answer": text}


def test_keeps_report_scope_and_judgment_without_new_lookup(monkeypatch, tmp_path) -> None:
    run_id = _report(tmp_path, "correction")
    for name in list(TOOLS):       # 다시 조회하면 바로 실패하게
        monkeypatch.setitem(TOOLS, name, None)
    res = follow_up(run_id, QUESTION)
    assert (res["kept"]["fund_key"], res["kept"]["as_of_date"], res["kept"]["file_id"]) == ("Synthetic Fund", "2026-03-31", "2")
    assert res["kept"]["outcomes"] == ["held"] and res["new_lookups"] == []
    assert "(60,000,000 + 75,000,000) ÷ 100,000,000 = 1.35" in res["markdown"]
    assert '파일 2 · 1쪽 · Synthetic Fund / Net Asset Value · 원문 "$75.0"' in res["markdown"]


def test_explanation_with_raw_number_is_rewritten_then_dropped(monkeypatch, tmp_path) -> None:
    run_id = _report(tmp_path, "normal")
    _replies(monkeypatch, _answer("공시값은 9.99배입니다."), _answer("공시값은 {vr_10.disclosed}입니다."))
    assert "공시값은 1.30배입니다." in follow_up(run_id, QUESTION)["explanation"]
    _replies(monkeypatch, _answer("공시값은 9.99배입니다."), _answer("공시값은 9.99배입니다."))
    res = follow_up(run_id, QUESTION)
    assert not res["explained_by_model"] and "9.99" not in res["markdown"] and "= 1.30" in res["markdown"]


def test_record_is_shown_even_if_llm_fails(monkeypatch, tmp_path) -> None:
    run_id = _report(tmp_path, "normal")
    _replies(monkeypatch, LLMFailed("연결 실패", 1))
    res = follow_up(run_id, QUESTION)
    assert res["explanation"] == followup.NO_EXPLANATION and "= 1.30" in res["markdown"]


def test_out_of_scope_question_gets_no_values(monkeypatch, tmp_path) -> None:
    run_id = _report(tmp_path, "normal")
    _replies(monkeypatch, _answer("다른 펀드는 {vr_10.disclosed}입니다.", in_scope=False))
    res = follow_up(run_id, "다른 펀드의 IRR도 알려 주세요.")
    assert res["explanation"] == followup.OUT_OF_SCOPE and "1.30" not in res["markdown"]


def test_each_followup_is_saved_and_original_is_unchanged(tmp_path) -> None:
    run_id = _report(tmp_path, "normal")
    before = (tmp_path / f"{run_id}_report.json").read_bytes()
    follow_up(run_id, QUESTION)
    follow_up(run_id, "작업 순서를 보여 주세요.")
    assert {p.name for p in tmp_path.glob("*_followup*.md")} == {f"{run_id}_followup1.md", f"{run_id}_followup2.md"}
    assert (tmp_path / f"{run_id}_report.json").read_bytes() == before


def test_model_gets_no_values(tmp_path) -> None:
    run_id = _report(tmp_path, "normal")
    rec = json.loads((tmp_path / f"{run_id}_report.json").read_text(encoding="utf-8"))
    sent = json.dumps(build_followup_context({**rec, "question": QUESTION, "report_status": "승인"}), ensure_ascii=False)
    assert "1.30" not in sent and "$100.0" not in sent


def test_model_gets_review_reason_and_lookup_order(tmp_path) -> None:
    run_id = _report(tmp_path, "unverified")
    rec = json.loads((tmp_path / f"{run_id}_report.json").read_text(encoding="utf-8"))
    ctx = build_followup_context({**rec, "question": QUESTION, "report_status": "승인"})
    assert ctx["review_reasons"] == [{"id": "vr_17", "reason": "원문 근거 미확인", "source_not_found": ["잔존가치"]}]
    assert ctx["lookups_in_order"][0]["tool"] == "검증 결과 조회"
    assert "empty" in [x["status"] for x in ctx["lookups_in_order"]]


def test_run_without_report_is_rejected(tmp_path) -> None:
    run_id = _report(tmp_path, "missing_info")
    with pytest.raises(ValueError, match="보고서가 없는 실행"):
        follow_up(run_id, QUESTION)


@pytest.mark.parametrize(("scenario", "shown"), [
    ("normal", "보고서 상태: 승인"), ("reject", "보고서 상태: 반려 · 공시 TVPI 원문 재확인 필요"), ("tool_limit", "보고서 상태: 승인 (일부 미완) · [미완]")])
def test_report_status_is_shown(tmp_path, scenario: str, shown: str) -> None:
    assert shown in follow_up(_report(tmp_path, scenario), QUESTION)["markdown"]


def test_unknown_run_is_reported(monkeypatch, capsys) -> None:
    monkeypatch.setattr("sys.argv", ["followup", "nope", QUESTION])
    with pytest.raises(SystemExit):
        followup.main()
    assert "실행 기록이 없음" in capsys.readouterr().err


@pytest.mark.parametrize(("scenario", "status"), [("normal", "승인"), ("reject", "반려")])
def test_model_gets_report_status(monkeypatch, tmp_path, scenario: str, status: str) -> None:
    run_id, seen = _report(tmp_path, scenario), []

    def call(_node, _purpose, state, *_, **__):
        seen.append(build_followup_context(state))
        return _answer("답변입니다."), 1

    monkeypatch.setattr(followup, "call_json", call)
    follow_up(run_id, QUESTION)
    assert seen[0]["report"]["status"] == status
