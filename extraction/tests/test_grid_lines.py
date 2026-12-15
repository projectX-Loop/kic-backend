import json

import numpy as np
from conftest import FixtureLayout, make_pdf

from extraction.catalog_builder import build_catalog
from extraction.cell_extractor import extract_cells
from extraction.grid_lines import column_gaps, draw_grid
from extraction.records import LayoutBox

WORDS = [{"text": "*", "bbox_px": [30, 110, 40, 130]}, {"text": "2006", "bbox_px": [80, 110, 120, 130]},
         {"text": "Alpha", "bbox_px": [160, 110, 220, 130]}, {"text": "Fund", "bbox_px": [225, 110, 260, 130]},
         {"text": "$1.0", "bbox_px": [500, 110, 540, 130]}]


def table_image() -> np.ndarray:
    """머리글 띠(글줄 사이 틈 포함) + 연한 행선 2개. 행선은 `*` 오른쪽(x=60)에서 시작한다."""
    im = np.full((200, 600, 3), 255, np.uint8)
    im[20:90, 20:580] = (30, 40, 70)
    im[50:54, 100:300] = 255            # 머리글 안 두 글줄 사이
    im[100, 60:580] = im[140, 60:580] = 190
    for w in WORDS:
        x0, y0, x1, y1 = w["bbox_px"]
        im[y0:y1, x0:x1] = 60
    return im


def test_column_gaps_are_between_words_not_inside_cells():
    assert column_gaps(WORDS) == [60, 140, 380]      # "Alpha Fund" 사이(5px)는 열이 아니다
    assert column_gaps([]) == []


def test_draws_closed_cells_and_leaves_text_and_header_alone():
    src = table_image()
    out = draw_grid(src, WORDS)
    assert (out[100, 24:580] == 0).all()             # 행선이 `*` 칸까지 이어진다
    assert (out[102:138, 60] == 0).all() and (out[102:138, 380] == 0).all()   # 열 경계선
    assert (out[30:140, 14] == 0).all()              # 왼쪽 테두리(잉크 왼쪽 끝 20에서 6픽셀 밖)
    for w in WORDS:
        x0, y0, x1, y1 = w["bbox_px"]
        assert (out[y0 + 2:y1 - 2, x0:x1] == 60).all()    # 글자는 그대로
    assert (out[52, 150:290] == 255).all()           # 머리글 글줄 사이에 가로선을 긋지 않는다(x=140은 열 경계선)
    assert (src == table_image()).all()              # 원본 배열을 바꾸지 않는다


def test_no_words_means_no_column_lines_and_blank_image_is_untouched():
    out = draw_grid(table_image(), [])
    assert (out[110:130, 60] == 255).all() and (out[100, 24:580] == 0).all()
    blank = np.full((50, 50, 3), 255, np.uint8)
    assert draw_grid(blank, []) is blank


class Recorder:
    def __init__(self): self.images = []
    def read(self, image):
        self.images.append(image)
        return "<table><tr><td>2000</td><td>Alpha</td><td>1.0</td></tr></table>"


def test_option_changes_only_the_image_given_to_the_model(tmp_path):
    page = [(120, 150, "2000"), (160, 150, "Alpha"), (240, 150, "$1.0")]
    d = build_catalog(make_pdf(tmp_path / "doc.pdf", [page]), tmp_path / "out",
                      FixtureLayout([[LayoutBox("table", 0.9, (278, 278, 833, 833))]]))
    png = (d / "tables/p001_t0.png").read_bytes()
    r = Recorder()
    extract_cells(d, r)
    extract_cells(d, r, force=True, grid_lines=True)
    assert not (r.images[0] == r.images[1]).all()
    assert (d / "tables/p001_t0.png").read_bytes() == png
    assert json.loads((d / "tables/p001_t0.summary.json").read_text(encoding="utf-8"))["stage2"]["grid_lines"] is True
