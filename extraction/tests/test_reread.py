"""2단: 원문과 다른 칸(mismatch)만 잘라 다시 읽기(2026-12-15 설계). 다시 읽은 글이 원문과 같을 때만 match."""
import json

import numpy as np
import pytest
from conftest import FixtureLayout, make_pdf
from PIL import Image
from test_table_split import NAMES, cells, doc_dir, table  # noqa: F401 — doc_dir는 시험 문서(Year/Name 세 줄)

from extraction.catalog_builder import build_catalog
from extraction.cell_extractor import PAD, ZOOM, _cell_image, _cell_lines, extract_cells
from extraction.grid_lines import draw_grid
from extraction.records import LayoutBox
from extraction.table_grid import parse_table_html

WHOLE = table("Alpha", "Bata", "Gamma")          # 둘째 줄 이름을 잘못 읽었다


class Reader:
    """표 읽기는 주어진 HTML, 글자 읽기는 주어진 글(예외면 그것을 낸다). 글자 읽기로 받은 그림을 적어 둔다."""

    def __init__(self, html: str, again=""):
        self._html, self._again, self.texts = html, again, []

    def read(self, image):
        return self._html

    def read_text(self, image):
        self.texts.append(image)
        if isinstance(self._again, Exception):
            raise self._again
        return self._again


def run(d, html=WHOLE, again="", **kw):
    r = Reader(html, again)
    return r, extract_cells(d, r, retry_split=False, **kw)


def stage2(d):
    return json.loads((d / "tables/p001_t0.summary.json").read_text(encoding="utf-8"))["stage2"]


def test_reread_that_equals_the_source_confirms_the_cell(doc_dir):
    r, _ = run(doc_dir, again="Beta")
    c = cells(doc_dir)[2, 1]
    assert (c["status"], c["match_rule"], c["value"], c["ocr_value"], c["reread_value"]) == \
           ("match", "exact", "Beta", "Bata", "Beta")
    assert stage2(doc_dir)["reread"] == {"cells": 1, "matched": 1} and stage2(doc_dir)["counts"]["mismatch"] == 0
    assert cells(doc_dir)[1, 1]["reread_value"] is None and len(r.texts) == 1     # 맞은 칸은 다시 읽지 않는다


@pytest.mark.parametrize("again", ["Bata", ""])
def test_reread_that_still_differs_keeps_the_mismatch(doc_dir, again):
    run(doc_dir, again=again)
    c = cells(doc_dir)[2, 1]
    assert (c["status"], c["match_rule"], c["reread_value"]) == ("mismatch", None, again)
    assert stage2(doc_dir)["reread"] == {"cells": 1, "matched": 0}


def test_reread_is_refused_when_the_words_reach_into_the_next_column(doc_dir):
    # 둘째 줄을 한 칸으로 읽었다: 두 칸의 원문 단어가 그 칸에 배정된다. 잘라 읽으면 그 단어들이 나오는 것이 당연하다
    html = WHOLE.replace("<td>2001</td><td>Bata</td>", "<td>2001 Bata</td><td></td>")
    run(doc_dir, html=html, again="2001 Beta")
    c = cells(doc_dir)[2, 0]
    assert (c["status"], c["value"], c["reread_value"]) == ("mismatch", "2001 Beta", "2001 Beta")
    assert stage2(doc_dir)["col_conflicts"] == [] and stage2(doc_dir)["reread"] == {"cells": 1, "matched": 0}


def test_nothing_is_asked_when_no_cell_mismatches(doc_dir):
    r, _ = run(doc_dir, html=table(*NAMES), again="x")
    assert r.texts == [] and stage2(doc_dir)["reread"] == {"cells": 0, "matched": 0}


def test_switched_off(doc_dir):
    r, _ = run(doc_dir, again="Beta", reread=False)
    c = cells(doc_dir)[2, 1]
    assert r.texts == [] and stage2(doc_dir)["reread"] is None and (c["status"], c["reread_value"]) == ("mismatch", None)


def test_table_without_a_text_layer_is_not_reread(tmp_path):
    d = build_catalog(make_pdf(tmp_path / "scan.pdf", [[]]), tmp_path / "o",
                      FixtureLayout([[LayoutBox("table", 0.9, (278, 278, 833, 833))]]))
    r, _ = run(d, html=table(*NAMES), again="x")
    assert r.texts == [] and stage2(d)["reread"] == {"cells": 0, "matched": 0}


def test_failing_text_read_keeps_the_table_reading(doc_dir):
    # 다시 읽기는 보정일 뿐이다: 실패해도 표 읽기 결과는 낸다. 칸은 mismatch로 남는다
    _, result = run(doc_dir, again=RuntimeError("CUDA out of memory"))
    c = cells(doc_dir)[2, 1]
    assert result == {"p001_t0": "written"} and (c["status"], c["reread_value"]) == ("mismatch", None)
    assert stage2(doc_dir)["reread"] == {"error": "RuntimeError: CUDA out of memory"}


def test_cell_picture_is_cut_from_the_picture_without_grid_lines(tmp_path):
    # 이름이 두 단어로 떨어져 있어 --grid-lines의 열 경계선이 이름 칸 한가운데를 지난다
    page = [(120, 120, "Year"), (160, 120, "Name")]
    for i, name in enumerate(NAMES):
        page += [(120, 160 + 90 * i, str(2000 + i)), (160, 160 + 90 * i, name), (260, 160 + 90 * i, "One")]
    d = build_catalog(make_pdf(tmp_path / "doc.pdf", [page]), tmp_path / "out",
                      FixtureLayout([[LayoutBox("table", 0.9, (278, 278, 833, 1100))]]))
    r, _ = run(d, html=table("Alpha One", "Bata One", "Gamma One"), again="Beta One", grid_lines=True)
    with Image.open(d / "tables/p001_t0.png") as im:
        raw = np.asarray(im.convert("RGB"))
    box = cells(d)[2, 1]["bbox_px"]
    words = json.loads((d / "tables/p001_t0.json").read_text(encoding="utf-8"))["words"]
    assert (r.texts[0] == _cell_image(raw, box)).all()
    assert (r.texts[0] != _cell_image(draw_grid(raw, words), box)).any()      # 선을 그린 그림에서 잘랐다면 달랐다


def test_cell_image_pads_white_and_does_not_wrap_at_the_edge():
    out = _cell_image(np.zeros((20, 30, 3), np.uint8), (-3.0, 0.2, 10.5, 8.0))   # 왼쪽이 그림 밖
    assert out.shape == ((8 + 2 * PAD) * ZOOM, (11 + 2 * PAD) * ZOOM, 3)
    assert (out[0, 0] == 255).all() and (out[out.shape[0] // 2, out.shape[1] // 2] == 0).all()


# ---------- 다시 읽기가 구조 오류를 덮지 않는다(2026-12-15 독립 검토) ----------
# 단어 상자를 잘라 읽으면 그 단어가 나오는 것이 당연하다. 아래는 모두 "잘라 읽으니 원문 글자가 그대로 나왔다"고 두고,
# 그래도 match로 올리면 안 되는 경우다.

def W(text, x0, y0, x1, y1):
    return {"text": text, "bbox_px": [x0, y0, x1, y1], "superscript": False, "outside_region": False}


def tab(*rows):
    return "<table>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</table>"


def reread_all(words, html):
    """(칸 → 상태, 요약 나머지). mismatch 칸마다 다시 읽은 글 = 그 칸에 배정된 원문 글."""
    meta = {"table_id": "t", "page": 1, "words": words, "crop_origin_px": [0, 0], "dpi": 200, "footnotes": [],
            "document": {"id": "d", "version": 1}}
    grid = parse_table_html(html)
    again = {(x["row"], x["col"]): x["value"] for x in _cell_lines(meta, grid)[0] if x["status"] == "mismatch"}
    lines, rest = _cell_lines(meta, grid, again)
    return {(x["row"], x["col"]): x["status"] for x in lines}, rest


YEAR_NAME = [W("Year", 10, 10, 50, 30), W("Name", 100, 10, 150, 30), W("2001", 10, 50, 50, 70), W("Beta", 100, 50, 150, 70)]


def test_word_of_a_column_the_table_reading_dropped_is_not_confirmed():
    # 원문은 Name | 2023 | 2024 | 2025인데 표 읽기가 2024 열을 통째로 빠뜨렸다: 그 열 값이 옆 칸에 붙어 "1,234 9,999"가 된다
    words = [W("Name", 10, 10, 60, 30), W("2023", 200, 10, 240, 30), W("2024", 300, 10, 340, 30), W("2025", 400, 10, 440, 30)]
    for i, (a, b, c, d) in enumerate([("Alpha", "5,678", "1,234", "9,999"), ("Beta", "6,000", "2,000", "8,000")]):
        y = 50 + 40 * i
        words += [W(a, 10, y, 60, y + 20), W(b, 195, y, 240, y + 20), W(c, 295, y, 340, y + 20), W(d, 395, y, 440, y + 20)]
    status, rest = reread_all(words, tab(("Name", "2023", "2025"), ("Alpha", "5,678", "9,999"), ("Beta", "6,000", "8,000")))
    assert rest["reread"] == {"cells": 3, "matched": 0} and [status[r, 2] for r in range(3)] == ["mismatch"] * 3


def test_half_of_a_wrapped_cell_is_not_confirmed():
    # 원문은 "Gross Return" / "of portfolio" 두 줄인데 표 읽기가 한 글자를 잘못 읽어 둘째 줄이 배정되지 않았다
    words = [W("Item", 10, 10, 60, 30), W("Value", 200, 10, 250, 30),
             W("Gross", 10, 50, 60, 70), W("Return", 65, 50, 120, 70), W("1.5", 210, 50, 240, 70),
             W("of", 10, 75, 30, 95), W("portfolio", 35, 75, 110, 95),
             W("Net", 10, 120, 40, 140), W("1.2", 210, 120, 240, 140)]
    status, rest = reread_all(words, tab(("Item", "Value"), ("Gross Retrun of portfolio", "1.5"), ("Net", "1.2")))
    assert status[1, 0] == "mismatch" and rest["reread"] == {"cells": 1, "matched": 0}
    assert [u["text"] for u in rest["unassigned_words"]] == ["of", "portfolio"]


def test_merged_cell_is_not_confirmed():                # 합친 칸은 열 충돌 검사를 받지 않는다
    words = YEAR_NAME + [W("2002", 10, 90, 50, 110), W("Gamma", 100, 90, 160, 110)]
    status, rest = reread_all(words, "<table><tr><td>Year</td><td>Name</td></tr><tr><td colspan=2>2001 Bata</td></tr>"
                                     "<tr><td>2002</td><td>Gamma</td></tr></table>")
    assert status[1, 0] == "mismatch" and rest["reread"] == {"cells": 1, "matched": 0}


def test_cells_that_conflict_only_together_are_both_refused():
    # 열 1에 맞은 칸이 하나도 없다. 한 칸씩 보면 둘 다 충돌이 없지만 함께 올리면 열 0이 열 1 자리를 침범한다
    words = [w for w in YEAR_NAME if w["text"] != "Name"] + [W("2002", 10, 90, 50, 110), W("Gamma", 100, 90, 160, 110)]
    status, rest = reread_all(words, tab(("Year", ""), ("2001 Bata", ""), ("2002", "Gamna")))
    assert (status[1, 0], status[2, 1]) == ("mismatch", "mismatch")
    assert rest["reread"] == {"cells": 2, "matched": 0} and rest["col_conflicts"] == []


def test_cell_in_a_column_that_already_conflicts_is_not_confirmed():
    # 셋째 줄의 긴 값이 열 1 자리까지 뻗어 열 0·1이 이미 충돌한다. "충돌 목록이 그대로"는 근거가 못 된다
    words = YEAR_NAME + [W("Twothousandtwo", 10, 90, 120, 110), W("Gamma", 130, 90, 180, 110)]
    status, rest = reread_all(words, tab(("Year", "Name"), ("2001", "Bata"), ("Twothousandtwo", "Gamma")))
    assert rest["col_conflicts"] == [0, 1] and status[1, 1] == "mismatch"
    assert rest["reread"] == {"cells": 1, "matched": 0}
