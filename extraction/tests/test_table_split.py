import json

import numpy as np
import pytest
from conftest import FixtureLayout, FixtureReader, make_pdf

from extraction.__main__ import main
from extraction.catalog_builder import build_catalog
from extraction.cell_extractor import extract_cells
from extraction.records import LayoutBox
from extraction.table_grid import parse_table_html
from extraction.table_split import split_images, stitch


def word(y: int) -> dict:
    return {"text": "w", "bbox_px": [10, y, 40, y + 20]}


def rows_image(height: int = 240) -> np.ndarray:
    """행마다 값이 다른 그림: 조각의 첫 열 값이 곧 원래 y라 어느 행이 어디로 갔는지 보인다."""
    return np.repeat(np.arange(height, dtype=np.uint8), 300).reshape(height, 100, 3)


def source_rows(piece: np.ndarray) -> list[int]:
    return piece[:, 0, 0].tolist()


HEAD = word(5)                                   # 머리글 띠는 y 38에서 끝난다
BODY = [word(40 + 30 * i) for i in range(6)]     # 본문 글줄 y 40~60, 70~90, …, 190~210


def test_cuts_avoid_words_and_later_pieces_get_the_header():
    pieces = split_images(rows_image(), [HEAD, *BODY], header_px=38)
    # 높이 240의 1/3 = 80은 둘째 글줄 안이라 가장 가까운 빈 y 86으로 옮긴다. 2/3 = 160은 글줄 사이라 그대로
    assert [source_rows(p) for p in pieces] == [
        list(range(86)), [*range(38), *range(86, 160)], [*range(38), *range(160, 240)]]


def test_two_body_lines_make_two_pieces_and_one_makes_none():
    assert len(split_images(rows_image(), [HEAD, *BODY[:2]], header_px=38)) == 2
    assert split_images(rows_image(), [HEAD, BODY[0]], header_px=38) == []


def grid(*rows):
    return parse_table_html("<table>" + "".join(
        "<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</table>")


def test_stitch_keeps_the_header_once_and_renumbers_rows():
    got = stitch([grid("YN", "0A"), grid("YN", "1B", "2C"), grid("YN", "3D")], depth=1)
    assert [(c.row, c.col, c.text) for c in got] == [
        (0, 0, "Y"), (0, 1, "N"), (1, 0, "0"), (1, 1, "A"), (2, 0, "1"), (2, 1, "B"),
        (3, 0, "2"), (3, 1, "C"), (4, 0, "3"), (4, 1, "D")]


def test_stitch_drops_every_repeated_header_row():
    got = stitch([grid("G-", "YN", "0A"), grid("G-", "YN", "1B")], depth=2)
    assert [(c.row, c.text) for c in got if c.col == 0] == [(0, "G"), (1, "Y"), (2, "0"), (3, "1")]


def test_stitch_refuses_pieces_with_different_column_counts():       # 열이 밀린 조각을 추측해 맞추지 않는다
    with pytest.raises(ValueError, match="열 수"):
        stitch([grid("YN", "0A"), grid("YNX", "1B-")], depth=1)


# ---------- 2단에 붙였을 때 ----------

NAMES = ("Alpha", "Beta", "Gamma")


@pytest.fixture
def doc_dir(tmp_path):
    """머리글 + 본문 세 줄. 줄 사이가 넓어 본문 한 줄이 조각 하나가 된다."""
    page = [(120, 120, "Year"), (160, 120, "Name")]
    for i, name in enumerate(NAMES):
        page += [(120, 160 + 90 * i, str(2000 + i)), (160, 160 + 90 * i, name)]
    return build_catalog(make_pdf(tmp_path / "doc.pdf", [page]), tmp_path / "out",
                         FixtureLayout([[LayoutBox("table", 0.9, (278, 278, 833, 1100))]]))


def table(*names: str, first: int = 2000) -> str:
    body = "".join(f"<tr><td>{first + i}</td><td>{n}</td></tr>" for i, n in enumerate(names))
    return f"<table><tr><td>Year</td><td>Name</td></tr>{body}</table>"


PIECES = [table("Alpha"), table("Beta", first=2001), table("Gamma", first=2002)]


class Recorder:
    """부를 때마다 다음 HTML을 내고 받은 그림을 적어 둔다."""

    def __init__(self, *outs: str):
        self._outs, self.images = iter(outs), []

    def read(self, image):
        self.images.append(image)
        return next(self._outs)

    def read_text(self, image):
        return ""


class Broken(Recorder):
    """통째 읽기 다음부터는 모델이 실패한다."""

    def read(self, image):
        if self.images:
            self.images.append(image)
            raise RuntimeError("CUDA out of memory")
        return super().read(image)


def cells(d):
    lines = (d / "tables/p001_t0.cells.jsonl").read_text(encoding="utf-8").splitlines()
    return {(x["row"], x["col"]): x for x in map(json.loads, lines)}


def split_info(d):
    return json.loads((d / "tables/p001_t0.summary.json").read_text(encoding="utf-8"))["stage2"]["split"]


def test_misread_body_is_reread_in_pieces_and_the_better_reading_wins(doc_dir):
    r = Recorder(table("Alpha", "Bata", "Gamma"), *PIECES)
    assert extract_cells(doc_dir, r, retry_split=True) == {"p001_t0": "written"}
    assert len(r.images) == 4 and all(len(p) < len(r.images[0]) for p in r.images[1:])
    got = cells(doc_dir)
    assert (got[2, 1]["ocr_value"], got[2, 1]["status"]) == ("Beta", "match")
    assert sorted(got) == [(r_, c) for r_ in range(4) for c in range(2)]     # 머리글은 한 번만
    info = split_info(doc_dir)
    assert info == {"used": True, "pieces": 3, "match_plain": info["match_split"] - 1, "match_split": 8}


def test_piece_read_that_fails_keeps_the_whole_reading(doc_dir):       # 조각 읽기는 보정일 뿐이다
    r = Broken(table("Alpha", "Bata", "Gamma"))
    assert extract_cells(doc_dir, r) == {"p001_t0": "written"}
    info = split_info(doc_dir)
    assert info["used"] is False and "CUDA" in info["reason"] and "CUDA" in info["reason_grid"]
    assert len(r.images) == 3 and cells(doc_dir)[2, 1]["status"] == "mismatch"


def test_row_missing_from_the_whole_reading_also_triggers_the_reread(doc_dir):
    r = Recorder(table("Alpha", "Beta"), *PIECES)                    # 읽은 칸은 다 맞지만 원문 한 줄이 남는다
    extract_cells(doc_dir, r, retry_split=True)
    assert len(r.images) == 4 and split_info(doc_dir)["used"] and cells(doc_dir)[3, 1]["value"] == "Gamma"


def test_body_that_matches_the_source_is_read_once(doc_dir):
    r = Recorder(table(*NAMES))
    extract_cells(doc_dir, r, retry_split=True)
    assert len(r.images) == 1 and split_info(doc_dir)["used"] is False


def test_header_only_mismatch_is_not_reread(doc_dir):                # 조각에도 같은 머리글 그림이 붙는다
    r = Recorder(table(*NAMES).replace("Year", "Vintage"))
    extract_cells(doc_dir, r, retry_split=True)
    assert len(r.images) == 1 and cells(doc_dir)[0, 0]["status"] != "match"


def test_unmatched_first_body_row_hides_where_the_header_ends_so_nothing_is_cut(doc_dir):
    whole = table(*NAMES).replace("2000", "9999").replace("Alpha", "Zzzzz")
    r = Recorder(whole)
    assert extract_cells(doc_dir, r, retry_split=True) == {"p001_t0": "written"}
    assert len(r.images) == 1 and "머리글" in split_info(doc_dir)["reason"]


@pytest.mark.parametrize("pieces, reason", [
    ([PIECES[0], table("Bata", first=2001), PIECES[2]], None),                               # 나아지지 않음
    ([PIECES[0], PIECES[1].replace("<td>Beta</td>", "<td>Beta</td><td></td>"), PIECES[2]], "열 수"),
    ([PIECES[0], "<p>표 아님</p>", PIECES[2]], "<tr>"),
])
def test_whole_reading_is_kept_unless_the_pieces_are_better(doc_dir, pieces, reason):
    r = Recorder(table("Alpha", "Bata", "Gamma"), *pieces, *pieces)   # 그림 그대로 조각, 이어서 격자선 조각
    assert extract_cells(doc_dir, r, retry_split=True) == {"p001_t0": "written"}
    assert cells(doc_dir)[2, 1]["ocr_value"] == "Bata"
    info = split_info(doc_dir)
    assert info["used"] is False and info["grid"] is False and info["pieces"] == 3
    assert reason is None or (reason in info["reason"] and reason in info["reason_grid"])


BAD = [PIECES[0], table("Bata", first=2001), PIECES[2]]


def test_grid_pieces_are_tried_when_plain_pieces_leave_the_body_wrong(doc_dir):
    r = Recorder(table("Alpha", "Bata", "Gamma"), *BAD, *PIECES)
    assert extract_cells(doc_dir, r, retry_split=True) == {"p001_t0": "written"}
    assert len(r.images) == 7
    assert all(a.shape == b.shape and (a != b).any() for a, b in zip(r.images[1:4], r.images[4:]))  # 같은 조각, 선만 더
    assert cells(doc_dir)[2, 1]["status"] == "match"
    assert split_info(doc_dir) == {"used": True, "pieces": 3, "match_plain": 7, "match_split": 7,
                                   "grid": True, "match_grid": 8}


def test_ruled_picture_is_cut_only_once(doc_dir):                    # --grid-lines: 처음부터 선이 있다
    r = Recorder(table("Alpha", "Bata", "Gamma"), *BAD)
    extract_cells(doc_dir, r, grid_lines=True, retry_split=True)
    assert len(r.images) == 4 and "grid" not in split_info(doc_dir)


def test_switched_off_nothing_is_cut(doc_dir):
    r = Recorder(table("Alpha", "Bata", "Gamma"))
    extract_cells(doc_dir, r, retry_split=False)
    assert len(r.images) == 1 and split_info(doc_dir) is None


def test_cutting_is_the_default(doc_dir):
    r = Recorder(table("Alpha", "Bata", "Gamma"), *PIECES)
    extract_cells(doc_dir, r)
    assert len(r.images) == 4 and split_info(doc_dir)["used"]


def test_no_text_layer_cannot_be_judged_so_it_is_read_once(tmp_path):
    d = build_catalog(make_pdf(tmp_path / "scan.pdf", [[]]), tmp_path / "o",
                      FixtureLayout([[LayoutBox("table", 0.9, (278, 278, 833, 833))]]))
    r = Recorder(table(*NAMES))
    extract_cells(d, r, retry_split=True)
    assert len(r.images) == 1 and split_info(d)["used"] is False and "reason" in split_info(d)


def test_command_line_runs_the_whole_order_without_options(doc_dir):
    assert main(["cells", str(doc_dir)], reader=FixtureReader(table(*NAMES))) == 0
    stage2 = json.loads((doc_dir / "tables/p001_t0.summary.json").read_text(encoding="utf-8"))["stage2"]
    assert stage2["split"] == {"used": False, "reason": "본문이 원문과 맞는다"}
    assert stage2["reread"] == {"cells": 0, "matched": 0}


def test_retry_split_flag_is_gone(doc_dir):                          # 항상 켜져 있다
    with pytest.raises(SystemExit):
        main(["cells", str(doc_dir), "--retry-split"], reader=FixtureReader(table(*NAMES)))
