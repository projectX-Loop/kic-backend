import json

import pytest
from conftest import FixtureLayout, FixtureReader, make_pdf

from extraction.catalog_builder import build_catalog
from extraction.cell_extractor import extract_cells
from extraction.records import InputError, LayoutBox


@pytest.fixture
def doc_dir(tmp_path):        # 글 있는 한 쪽·표 하나짜리 1단 출력. 표 안에 "2000 Alpha $1.0"
    page = [(120, 150, "2000"), (160, 150, "Alpha"), (240, 150, "$1.0")]
    return build_catalog(make_pdf(tmp_path / "doc.pdf", [page]), tmp_path / "출력 폴더",
                         FixtureLayout([[LayoutBox("table", 0.9, (278, 278, 833, 833))]]))
HTML = "<table><tr><td>Year</td><td>Name</td><td>Cost</td></tr><tr><td>2000</td><td>Alpha</td><td>1.0</td></tr></table>"
def lines(d, tid="p001_t0"):
    return [json.loads(x) for x in (d / f"tables/{tid}.cells.jsonl").read_text(encoding="utf-8").splitlines()]
def summary(d, tid="p001_t0"):
    return json.loads((d / f"tables/{tid}.summary.json").read_text(encoding="utf-8"))


def test_writes_one_line_per_non_empty_cell(doc_dir):                # 검토 중점 5 포함(한글 경로)
    assert extract_cells(doc_dir, FixtureReader(HTML)) == {"p001_t0": "written"}
    rows = {(x["row"], x["col"]): x for x in lines(doc_dir)}
    cost = rows[1, 2]
    assert (cost["value"], cost["ocr_value"], cost["status"]) == ("$1.0", "1.0", "match")
    assert (cost["row_header"], cost["col_header"], cost["footnotes"], cost["outside_region"]) == ("Alpha", "Cost", [], False)
    assert list(cost) == ["doc_id", "version", "table_id", "page", "row", "col", "row_header", "col_header",
                          "value", "ocr_value", "reread_value", "status", "match_rule", "footnotes", "outside_region", "col_conflict",
                          "bbox_px", "bbox_pt", "col_header_path"]
    assert cost["col_header_path"] == ["Cost"]
    assert (cost["match_rule"], rows[0, 0]["match_rule"]) == ("exact", None)      # match가 아니면 null
    assert not any(x["col_conflict"] for x in lines(doc_dir))          # 열이 정렬된 표
    assert rows[0, 0]["status"] == "unmatched" and rows[0, 0]["bbox_px"] is None and rows[0, 0]["bbox_pt"] is None
    s = summary(doc_dir)["stage2"]
    assert (s["rows"], s["cols"]) == (2, 3) and set(s["counts"]) == {"match", "mismatch", "unmatched", "no_text_layer"}
    assert sum(s["counts"].values()) == len(lines(doc_dir))


def test_skips_existing_unless_forced(doc_dir):
    extract_cells(doc_dir, FixtureReader(HTML))
    assert extract_cells(doc_dir, FixtureReader(ValueError("부르면 안 됨"))) == {"p001_t0": "skipped"}
    assert extract_cells(doc_dir, FixtureReader(HTML), force=True) == {"p001_t0": "written"}


@pytest.mark.parametrize("bad", [ValueError("table 블록 없음"), "<p>not a table</p>"])
def test_unreadable_table_is_recorded_not_invented(doc_dir, bad):     # 검토 중점 4
    result = extract_cells(doc_dir, FixtureReader(bad))
    assert result["p001_t0"].startswith("error")
    assert not (doc_dir / "tables/p001_t0.cells.jsonl").exists()
    assert "error" in summary(doc_dir)["stage2"]


def test_no_text_layer(tmp_path):                                     # 검토 중점 1
    d = build_catalog(make_pdf(tmp_path / "scan.pdf", [[]]), tmp_path / "o",
                      FixtureLayout([[LayoutBox("table", 0.9, (278, 278, 833, 833))]]))
    extract_cells(d, FixtureReader(HTML))
    assert len(lines(d)) == 6                                         # HTML의 비지 않은 셀 6개
    assert all(x["status"] == "no_text_layer" and x["bbox_px"] is None and x["bbox_pt"] is None
               and x["value"] == x["ocr_value"] and x["col_conflict"] is False for x in lines(d))
    assert summary(d)["stage2"]["col_conflicts"] == []


def test_input_errors(doc_dir, tmp_path):
    with pytest.raises(InputError): extract_cells(tmp_path / "none", FixtureReader(HTML))
    with pytest.raises(InputError, match="p009_t9"): extract_cells(doc_dir, FixtureReader(HTML), tables=["p009_t9"])
    (doc_dir / "tables/p001_t0.png").unlink()
    with pytest.raises(InputError, match="png"): extract_cells(doc_dir, FixtureReader(HTML))
def test_broken_metadata(doc_dir):
    (doc_dir / "tables/p001_t0.json").write_text('{"table_id": "p001_t0"}', encoding="utf-8")
    with pytest.raises(InputError, match="p001_t0.json"): extract_cells(doc_dir, FixtureReader(HTML))


def test_stage2_is_added_and_stage1_is_untouched(doc_dir):
    path = doc_dir / "tables/p001_t0.summary.json"
    before = json.loads(path.read_text(encoding="utf-8"))
    assert list(before) == ["table_id", "stage1"]
    extract_cells(doc_dir, FixtureReader(HTML))
    after = json.loads(path.read_text(encoding="utf-8"))
    assert list(after) == ["table_id", "stage1", "stage2"] and after["stage1"] == before["stage1"]
    assert list(after["stage2"]) == ["rows", "cols", "ocr_model", "predict_seconds", "grid_lines", "split", "reread", "counts",
                                     "outside_region_cells", "col_conflicts", "unassigned_words", "coverage"]
    assert after["stage2"]["outside_region_cells"] == 0 and after["stage2"]["col_conflicts"] == []
    extract_cells(doc_dir, FixtureReader(ValueError("x")), force=True)          # 다시 돌려 실패해도 stage1은 그대로
    again = json.loads(path.read_text(encoding="utf-8"))
    assert again["stage1"] == before["stage1"] and list(again["stage2"]) == ["error"]
def test_missing_summary_file_is_not_an_error(doc_dir):
    (doc_dir / "tables/p001_t0.summary.json").unlink()
    assert extract_cells(doc_dir, FixtureReader(HTML)) == {"p001_t0": "written"}
    assert list(json.loads((doc_dir / "tables/p001_t0.summary.json").read_text(encoding="utf-8"))) == ["table_id", "stage2"]


def test_rows_with_shifted_columns_are_flagged(tmp_path):            # 최종 검토 수정 1
    page = [(120, 150, "2000"), (160, 150, "Alpha"), (120, 180, "2001"), (160, 180, "Beta")]
    d = build_catalog(make_pdf(tmp_path / "doc.pdf", [page]), tmp_path / "o",
                      FixtureLayout([[LayoutBox("table", 0.9, (278, 278, 833, 833))]]))
    shifted = "<table><tr><td></td><td>2000</td><td>Alpha</td></tr><tr><td>2001</td><td>Beta</td><td></td></tr></table>"
    extract_cells(d, FixtureReader(shifted))
    got = {(x["row"], x["col"]): x for x in lines(d)}
    assert {k: x["status"] for k, x in got.items()} == dict.fromkeys([(0, 1), (0, 2), (1, 0), (1, 1)], "match")
    # 열 0 = 2001(x 120~), 열 1 = 2000(x 120~)·Beta(x 160~), 열 2 = Alpha(x 160~): 0|1, 1|2가 겹친다
    assert summary(d)["stage2"]["col_conflicts"] == [0, 1, 2]
    assert all(x["col_conflict"] for x in got.values())


class SequenceReader:
    """부를 때마다 다음 결과를 낸다(예외면 던진다)."""
    def __init__(self, *outs): self._outs = iter(outs)
    def read(self, image):
        out = next(self._outs)
        if isinstance(out, Exception): raise out
        return out


def test_one_failing_table_does_not_stop_the_rest(tmp_path):         # 최종 검토 수정 3
    page = [(120, 150, "2000"), (160, 150, "Alpha"), (120, 450, "2001"), (160, 450, "Beta")]
    layout = [[LayoutBox("table", 0.9, (278, 278, 833, 555)), LayoutBox("table", 0.9, (278, 1110, 833, 1388))]]
    d = build_catalog(make_pdf(tmp_path / "doc.pdf", [page]), tmp_path / "o", FixtureLayout(layout))
    before = summary(d, "p001_t0")
    result = extract_cells(d, SequenceReader(RuntimeError("CUDA out of memory"), HTML))
    assert result["p001_t0"] == "error: RuntimeError: CUDA out of memory" and result["p001_t1"] == "written"
    after = summary(d, "p001_t0")
    assert after["stage1"] == before["stage1"] and after["stage2"] == {"error": "RuntimeError: CUDA out of memory"}
    assert not (d / "tables/p001_t0.cells.jsonl").exists() and lines(d, "p001_t1")


def test_failure_on_force_removes_old_cells(doc_dir):
    extract_cells(doc_dir, FixtureReader(HTML))
    assert extract_cells(doc_dir, FixtureReader(IndexError("list index out of range")), force=True) == {
        "p001_t0": "error: IndexError: list index out of range"}
    assert not (doc_dir / "tables/p001_t0.cells.jsonl").exists()


def test_input_error_from_reader_still_stops(doc_dir):
    with pytest.raises(InputError, match="모델"): extract_cells(doc_dir, FixtureReader(InputError("모델 폴더가 없다")))


def test_summary_that_is_not_an_object_is_an_input_error(doc_dir):
    (doc_dir / "tables/p001_t0.summary.json").write_text("[]", encoding="utf-8")
    with pytest.raises(InputError, match="p001_t0.summary.json"): extract_cells(doc_dir, FixtureReader(HTML))
