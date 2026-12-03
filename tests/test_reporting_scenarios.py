"""보고서 작성 에이전트 시나리오 테스트.

합성 데이터와 가짜 LLM으로 그래프 갈림길을 하나씩 실행하고 최종 상태를 확인한다.
DB 연결과 실제 LLM 호출은 없다. `reporting` extra(LangGraph)가 없으면 건너뛴다.
"""
import json

import pytest

pytest.importorskip("langgraph")

from reporting import nodes, runlog  # noqa: E402
from reporting.run import SCENARIOS, run  # noqa: E402
from reporting.tools import needs_review  # noqa: E402

EXPECTED_STATUS = {
    "normal": "completed",
    "no_issue": "completed",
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
