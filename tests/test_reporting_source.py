"""공통 입력 JSON 읽기 테스트. 합성 데이터를 파일로 옮겨 쓴다."""
import copy
import json

import pytest

pytest.importorskip("langgraph")

from reporting import nodes, runlog  # noqa: E402
from reporting.fakes import EVIDENCE, VALIDATIONS  # noqa: E402
from reporting.fields import validation_fields  # noqa: E402
from reporting.run import run  # noqa: E402
from reporting.source import SourceError, load_json  # noqa: E402

DATA = {"synthetic": True, "validations": [VALIDATIONS["15"]],
        "evidence": [{"file_id": f, "evidence_id": i, **e} for (f, i), e in EVIDENCE.items() if f == "6"]}


@pytest.fixture(autouse=True)
def _log_to_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(runlog, "LOG_DIR", tmp_path)
    monkeypatch.setattr(nodes, "LOG_DIR", tmp_path)


def _write(tmp_path, data: dict, name: str = "input.json") -> str:
    path = tmp_path / name        # 같은 경로는 한 번만 읽으므로 내용을 바꾸면 이름도 바꾼다
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _record(tmp_path) -> dict:
    [path] = tmp_path.glob("*_report.json")
    return json.loads(path.read_text(encoding="utf-8"))


def test_report_from_json_matches_synthetic_source(tmp_path) -> None:
    assert run("normal", data=_write(tmp_path, DATA), validation_id="15") == "completed"
    from_file = _record(tmp_path)
    next(tmp_path.glob("*_report.json")).unlink()
    run("mismatch")
    builtin = _record(tmp_path)
    assert from_file["report"] == builtin["report"] and from_file["trace"] == builtin["trace"]


def test_real_document_is_labelled(tmp_path) -> None:
    run("normal", data=_write(tmp_path, {**DATA, "synthetic": False}), validation_id="15")
    assert _record(tmp_path)["synthetic"] is False
    assert "데이터: 실제 문서" in next(tmp_path.glob("*_trace.md")).read_text(encoding="utf-8")


def test_values_seen_in_real_tables(tmp_path) -> None:
    """실제 표에 나오는 회계식 음수 (3.3)과 비어 있는 산출 기준·공시값·재계산값."""
    data = copy.deepcopy(DATA)
    v = data["validations"][0]
    v["basis"] = None
    next(i for i in v["inputs"] if i["role"] == "residual").update(raw_value="(3.3)", value="-3300000")
    v["computed_value"] = "0.57"
    run("normal", data=_write(tmp_path, data), validation_id="15")
    text = next(tmp_path.glob("*_trace.md")).read_text(encoding="utf-8")
    assert "(60,000,000 + (-3,300,000)) ÷ 100,000,000 = 0.57" in text and "산출 기준 확인 안 됨" in text
    assert validation_fields(v)["residual"] == "(3.3) (USD 백만)"
    v.update(disclosed_value=None, computed_value=None, difference=None)
    next(tmp_path.glob("*_report.json")).unlink()
    assert run("no_issue", data=_write(tmp_path, data, "empty.json"), validation_id="15") == "completed"
    assert "TVPI는 확인되지 않았습니다" in _record(tmp_path)["report"]["performance"]


def test_missing_page_is_not_shown_as_none(tmp_path) -> None:
    data = copy.deepcopy(DATA)
    for row in [*data["evidence"], *(link for i in data["validations"][0]["inputs"] for link in i["evidence"])]:
        row["page"] = None
    run("normal", data=_write(tmp_path, data), validation_id="15")
    text = next(tmp_path.glob("*_trace.md")).read_text(encoding="utf-8")
    assert "None" not in text and "쪽 번호 없음" in text


def test_unknown_validation_is_held(tmp_path) -> None:
    assert run("normal", data=_write(tmp_path, DATA), validation_id="999") == "held"


def test_validation_of_another_metric_is_held(tmp_path) -> None:
    data = _broken(lambda d: d["validations"][0].update(rule_code="IRR"))
    assert run("normal", data=_write(tmp_path, data), validation_id="15") == "held"
    assert "양식과 검증 규칙이 다름" in _record(tmp_path)["notice"]


def test_evidence_of_another_file_is_not_returned(tmp_path) -> None:
    tools = load_json(_write(tmp_path, DATA)).tools
    assert tools["근거 조회"](file_id="6", evidence_id="605")[0]["raw_text"] == "1.62x"
    assert tools["근거 조회"](file_id="1", evidence_id="605") == []


def _broken(change) -> dict:
    data = copy.deepcopy(DATA)
    change(data)
    return data


@pytest.mark.parametrize(("change", "message"), [
    (lambda d: d.pop("evidence"), r"파일: 빠진 칸 \['evidence'\]"),
    (lambda d: d["validations"][0].pop("outcome"), r"validations\[0\]: 빠진 칸 \['outcome'\]"),
    (lambda d: d["validations"][0].update(disclosed_value=1.62), "문자열이어야 하는 칸"),
    (lambda d: d["validations"][0].update(disclosed_value="1.62x"), r"십진수여야 하는 칸 \['disclosed_value'\]"),
    (lambda d: d["validations"][0]["inputs"][0].update(value="100,000,000"), "십진수여야 하는 칸"),
    (lambda d: d["validations"][0]["inputs"][0].update(raw_value=100.0), "문자열이어야 하는 칸"),
    (lambda d: d["validations"][0].update(fund_key=None), "문자열이어야 하는 칸"),
    (lambda d: d["validations"][0].update(inputs=None), "목록이어야 하는 칸"),
    (lambda d: d["validations"][0]["inputs"][0].update(evidence=None), "목록이어야 하는 칸"),
    (lambda d: d["validations"][0].update(outcome="ok"), "모르는 판정 'ok'"),
    (lambda d: d["validations"][0]["inputs"][0].update(role="fees"), "모르는 입력값 역할"),
    (lambda d: d["validations"][0]["inputs"].append(d["validations"][0]["inputs"][0]), "같은 역할의 입력값"),
    (lambda d: d["validations"][0]["inputs"][0]["evidence"][0].pop("page"), r"inputs\[0\].evidence\[0\]: 빠진 칸"),
    (lambda d: d["validations"].append(d["validations"][0]), "같은 ID가 두 번"),
    (lambda d: d.update(synthetic="no"), "true 또는 false"),
])
def test_wrong_shape_is_reported(tmp_path, change, message: str) -> None:
    with pytest.raises(SourceError, match=message):
        load_json(_write(tmp_path, _broken(change)))
