import json

import pytest
from conftest import FixtureLayout, make_pdf

from extraction.catalog_builder import build_catalog
from extraction.records import InputError, LayoutBox


def run(tmp_path, page_items, layout, out="out", **kw):  # 요구사항의 `pages`는 kw의 pages와 충돌해 이름만 바꿈
    pdf = make_pdf(tmp_path / "doc.pdf", page_items)
    return build_catalog(pdf, tmp_path / out, FixtureLayout(layout), **kw)
def box(label, x0, y0, x1, y1): return LayoutBox(label, 0.9, tuple(v * 200 / 72 for v in (x0, y0, x1, y1)))
def catalog(d): return json.loads((d / "catalog.json").read_text(encoding="utf-8"))
def report(d): return json.loads((d / "ocr_report.json").read_text(encoding="utf-8"))


def test_no_table_document_writes_empty_catalog(tmp_path):
    d = run(tmp_path, [[(50, 50, "hello")]], [[]])
    c, r = catalog(d), report(d)
    assert c["tables"] == [] and c["footnotes"] == [] and c["document"]["page_count"] == 1
    assert r["tables"] == [] and [u["text"] for u in r["uncovered_words"]] == ["hello"]


def test_existing_output_folder_is_an_error(tmp_path):
    d = run(tmp_path, [[]], [[]])
    before = {p.name: p.read_bytes() for p in d.iterdir() if p.is_file()}
    with pytest.raises(InputError, match="이미"): run(tmp_path, [[]], [[]])
    assert {p.name: p.read_bytes() for p in d.iterdir() if p.is_file()} == before   # 기존 폴더는 그대로
    run(tmp_path, [[]], [[]], version=2)          # 다른 버전은 된다


def test_failed_write_removes_the_new_folder(tmp_path, monkeypatch):      # 최종 검토 수정 4
    import extraction.catalog_builder as cb
    def broken(path, obj): raise OSError("디스크 가득")
    monkeypatch.setattr(cb, "_write_json", broken)
    with pytest.raises(OSError, match="디스크"): run(tmp_path, [[(120, 150, "a")]], [[box("table", 100, 100, 300, 300)]])
    assert not (tmp_path / "out" / "doc_v1").exists() and (tmp_path / "out").is_dir()


def test_rotated_page_words_land_on_the_ink(tmp_path):                    # 최종 검토 수정 2
    import numpy as np
    import pymupdf
    from PIL import Image
    src = make_pdf(tmp_path / "flat.pdf", [[(120, 150, "2000 Alpha")]])
    with pymupdf.open(src) as doc:
        doc[0].set_rotation(90)
        doc.save(tmp_path / "doc.pdf")
    d = build_catalog(tmp_path / "doc.pdf", tmp_path / "out", FixtureLayout([[box("table", 0, 0, 842, 595)]]))
    meta = json.loads((d / "tables/p001_t0.json").read_text(encoding="utf-8"))
    ink = np.argwhere(np.asarray(Image.open(d / "tables/p001_t0.png").convert("L")) < 200)
    (y0, x0), (y1, x1) = ink.min(0), ink.max(0)
    assert [x["text"] for x in meta["words"]] == ["2000", "Alpha"]
    for x in meta["words"]:
        cx, cy = (x["bbox_px"][0] + x["bbox_px"][2]) / 2, (x["bbox_px"][1] + x["bbox_px"][3]) / 2
        assert x0 <= cx <= x1 and y0 <= cy <= y1, (x["bbox_px"], (x0, y0, x1, y1))


def test_page_out_of_range(tmp_path):
    with pytest.raises(InputError, match="쪽"): run(tmp_path, [[]], [[]], pages={2})


def test_page_without_text_layer(tmp_path):                               # 검토 중점 1
    d = run(tmp_path, [[]], [[box("table", 100, 100, 300, 300)]])
    meta = json.loads((d / "tables/p001_t0.json").read_text(encoding="utf-8"))
    assert meta["words"] == [] and report(d)["tables"][0]["text_layer"] is False and meta["markers"] == []
    assert (d / "tables/p001_t0.png").exists()


def test_two_tables_and_korean_output_path(tmp_path):                     # 검토 중점 2, 5
    page = [(120, 150, "a"), (110, 240, "Second"), (120, 300, "b")]
    d = run(tmp_path, [page], [[box("table", 100, 260, 300, 400), box("table", 100, 100, 300, 200)]], out="출력 폴더")
    c = catalog(d)
    assert [t["table_id"] for t in c["tables"]] == ["p001_t0", "p001_t1"]
    assert c["tables"][0]["bbox_pt"][1] < c["tables"][1]["bbox_pt"][1]
    # 블록 없는 표 위 줄은 제목이 아니다
    assert c["tables"][0]["title"] is None and c["tables"][1]["title"] is None
    assert "Second" in [u["text"] for u in report(d)["uncovered_words"]]
    from PIL import Image
    assert Image.open(d / "tables/p001_t1.png").size == tuple(report(d)["tables"][1]["image_size_px"])


def test_adjacent_tables_on_one_pdf_line_table_keep_their_own_words(tmp_path):
    # 위아래로 붙은 두 표를 PyMuPDF가 선 표 하나로 본 경우. 둘 다 그 선 표로 넓히면 영역이 같아져 앞 표가 단어를 다 가져간다
    page = [(120, 150, "a"), (120, 300, "b")]
    layout = [[box("table", 100, 100, 300, 200), box("table", 100, 260, 300, 400)]]
    d = run(tmp_path, [page], layout, line_tables=lambda page: [(105.0, 105.0, 295.0, 395.0)])
    words = [[x["text"] for x in json.loads((d / f"tables/p001_t{i}.json").read_text(encoding="utf-8"))["words"]] for i in (0, 1)]
    assert words == [["a"], ["b"]]
    assert [t["bbox_pt"] for t in catalog(d)["tables"]] == [pytest.approx([100, 100, 300, 200]), pytest.approx([100, 260, 300, 400])]
    assert [(t["region_source"], t["pdf_lines_bbox_pt"]) for t in report(d)["tables"]] == [("layout", None)] * 2


def test_title_block_and_body_block_is_not_stored(tmp_path):
    # 본문 블록은 저장하지 않는다 — 설계서 2절 비목표·6.5 규칙 2
    page = [(110, 100, "Loose"), (110, 150, "Heading"), (120, 250, "cell"), (110, 350, "Body")]
    layout = [[box("table", 100, 200, 300, 300), box("paragraph_title", 100, 135, 300, 160),
               box("text", 100, 335, 300, 360)]]
    d = run(tmp_path, [page], layout)
    c, r, meta = catalog(d), report(d), json.loads((d / "tables/p001_t0.json").read_text(encoding="utf-8"))
    assert c["tables"][0]["title"] == "Heading"
    assert {"text": "Loose", "beside_table": None}.items() <= next(u for u in r["uncovered_words"] if u["text"] == "Loose").items()
    assert all(u["text"] != "Body" for u in r["uncovered_words"])
    assert [x["text"] for x in meta["words"]] == ["cell"] and "Body" not in c["tables"][0]["title"]


def test_crop_is_clipped_at_page_edge(tmp_path):
    d = run(tmp_path, [[(5, 20, "x")]], [[box("table", 2, 2, 100, 100)]])
    assert json.loads((d / "tables/p001_t0.json").read_text(encoding="utf-8"))["crop_origin_px"] == [0, 0]
