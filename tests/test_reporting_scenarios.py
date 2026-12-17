"""보고서 작성 에이전트 시나리오 테스트.

합성 데이터와 가짜 LLM으로 그래프 갈림길을 하나씩 실행하고 최종 상태를 확인한다.
DB 연결과 실제 LLM 호출은 없다. `reporting` extra(LangGraph)가 없으면 건너뛴다.
"""
import json

import pytest

pytest.importorskip("langgraph")

from reporting import nodes, runlog  # noqa: E402
from reporting.fakes import TEMPLATES, VALIDATIONS  # noqa: E402
from reporting.run import SCENARIOS, run  # noqa: E402
from reporting.tools import needs_review  # noqa: E402

EXPECTED_STATUS = {
    "normal": "completed",
    "no_issue": "completed",
    "correction": "completed",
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


def test_report_check_rejects_section_outside_template() -> None:
    state = {"draft": {"raw": {"performance": "a", "issues": "b", "extra": "c"}},
             "template": TEMPLATES["tvpi"], "evidence": {}}
    assert nodes._report_violations(state) == ["양식에 없는 절 'extra'"]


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
