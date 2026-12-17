"""8절 1단·2단 확인 기준(OPERF 2026Q1, 고정 레이아웃·고정 OCR)."""
import dataclasses
import json

import pytest
from conftest import FIXTURES, OPERF_PDF, FixtureLayout, FixtureReader, operf_layout
from PIL import Image

from extraction.catalog_builder import build_catalog
from extraction.cell_extractor import extract_cells
from extraction.document_loader import open_pdf, page_words
from extraction.records import px_to_pt
from extraction.text_normalizer import normalize

TITLE = "Oregon Public Employees Retirement Fund Private Equity Portfolio As of March 31, 2026 ($ in millions)"


def catalog(d): return json.loads((d / "catalog.json").read_text(encoding="utf-8"))
def report(d): return json.loads((d / "ocr_report.json").read_text(encoding="utf-8"))
def page1_meta(d): return json.loads((d / "tables/p001_t0.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    if not OPERF_PDF.exists():
        pytest.skip(f"OPERF PDF 없음: {OPERF_PDF}")
    d = build_catalog(OPERF_PDF, tmp_path_factory.mktemp("full"), FixtureLayout(operf_layout()))
    c = catalog(d)
    def load(tid, ext): return json.loads((d / f"tables/{tid}{ext}").read_text(encoding="utf-8"))
    return {"catalog": c, "report": report(d),
            "meta": {t["table_id"]: load(t["table_id"], ".json") for t in c["tables"]},
            "summary": {t["table_id"]: load(t["table_id"], ".summary.json") for t in c["tables"]}}


STARS = [12, 9, 7, 18, 10, 11, 16, 8, 3]
def test_footnotes(full):
    f = full["catalog"]["footnotes"]
    assert [x["marker"] for x in f] == ["*", "1"]
    assert [(x["marker"], x["page"]) for x in full["report"]["footnotes"]] == [("*", 9), ("1", 9)]
    assert f[0]["text"].startswith("Fund sold in the secondary market")
    assert f[1]["text"].startswith("Investments held less than three years") and f[1]["text"].endswith("Figures are net of fees.")
def test_table_index_and_stars(full):
    tables = full["catalog"]["tables"]
    assert [t["table_index"] for t in full["report"]["tables"]] == list(range(9))
    for t, n in zip(tables, STARS):
        assert sum(x["text"] == "*" for x in full["meta"][t["table_id"]]["words"]) == n
    assert all(u["text"] != "*" for u in full["report"]["uncovered_words"])
def test_page1_table(full):
    t, r = full["catalog"]["tables"][0], full["report"]["tables"][0]
    assert t["markers"] == ["*", "1"] and r["undefined_markers"] == []
    assert t["title"].startswith("Oregon Public Employees Retirement Fund")
    assert r["region_source"] == "layout+pdf_lines" and r["outside_region_words"] == 0
    for a, b in ((r["layout_bbox_pt"], t["bbox_pt"]), (r["pdf_lines_bbox_pt"], t["bbox_pt"])):
        assert b[0] <= a[0] and b[1] <= a[1] and a[2] <= b[2] and a[3] <= b[3]
    meta = full["meta"]["p001_t0"]
    assert meta["crop_origin_px"] == [73, 258] and r["image_size_px"] == [1516, 1796]
def test_every_table_has_the_block_title(full):
    assert [t["title"] for t in full["catalog"]["tables"]] == [TITLE] * 9
def test_without_title_blocks_title_is_null_and_words_are_reported(operf_pdf, tmp_path):
    layout = [[b for b in page if "title" not in b.label] for page in operf_layout()]
    d = build_catalog(operf_pdf, tmp_path, FixtureLayout(layout), pages={1})
    assert catalog(d)["tables"][0]["title"] is None
    left = " ".join(u["text"] for u in report(d)["uncovered_words"] if u["page"] == 1)
    assert "Oregon Public Employees Retirement Fund" in left
def test_catalog_is_short_and_report_holds_the_diagnostics(full):
    c, r = full["catalog"], full["report"]
    assert list(c) == ["document", "footnotes", "tables"]
    assert list(c["document"]) == ["id", "version", "source_path", "page_count", "as_of"]
    assert all(list(f) == ["marker", "text"] for f in c["footnotes"])
    assert all(list(t) == ["table_id", "page", "bbox_pt", "image", "title", "markers"] for t in c["tables"])
    assert list(r) == ["document", "footnotes", "tables", "pdf_tables_without_layout", "uncovered_words"]
    assert list(r["document"]) == ["id", "version", "sha256", "extracted_at", "layout_model", "dpi"]
    assert all(list(f) == ["marker", "page", "bbox_pt"] for f in r["footnotes"])
    assert all(list(t) == ["table_id", "table_index", "image_size_px", "region_source", "layout_bbox_pt",
                           "pdf_lines_bbox_pt", "outside_region_words", "undefined_markers", "text_layer"] for t in r["tables"])
    assert [t["table_id"] for t in r["tables"]] == [t["table_id"] for t in c["tables"]]
    assert list(full["meta"]["p001_t0"]) == ["document", "table_id", "page", "bbox_pt", "image", "title", "markers",
                                             "dpi", "padding_px", "crop_origin_px", "footnotes", "words"]
def test_summary_has_stage1_equal_to_the_report(full):
    for t in full["report"]["tables"]:
        s = full["summary"][t["table_id"]]
        assert list(s) == ["table_id", "stage1"]
        assert s["stage1"] == {k: t[k] for k in ("region_source", "outside_region_words", "undefined_markers", "text_layer")}
def test_word_coordinates_convert_back(full, operf_pdf):
    meta = full["meta"]["p001_t0"]
    with open_pdf(operf_pdf) as doc: source = page_words(doc[0])
    assert len(meta["words"]) > 600
    for x in meta["words"]:
        pt = px_to_pt(tuple(x["bbox_px"]), tuple(meta["crop_origin_px"]), 200)
        assert any(s.text == x["text"] and max(abs(a - b) for a, b in zip(s.bbox, pt)) < 0.01 for s in source)
def test_pages_option_keeps_document_wide_facts(operf_pdf, tmp_path):
    d = build_catalog(operf_pdf, tmp_path, FixtureLayout(operf_layout()), pages={1})
    c, r = catalog(d), report(d)
    assert len(c["footnotes"]) == 2 and [t["page"] for t in c["tables"]] == [1]
    assert [t["table_index"] for t in r["tables"]] == [0]


def narrowed(left_pt):            # 1쪽 표 상자의 x0만 left_pt로
    pages = operf_layout()
    i = next(i for i, b in enumerate(pages[0]) if b.label == "table")   # 고정 자료에 제목 블록이 앞에 있다
    b = pages[0][i]
    pages[0][i] = dataclasses.replace(b, bbox=(left_pt * 200 / 72, *b.bbox[1:]))
    return pages
def no_lines(page): return []
def test_narrow_with_lines_is_repaired(operf_pdf, tmp_path):          # 60pt, 선 있음
    meta = page1_meta(build_catalog(operf_pdf, tmp_path, FixtureLayout(narrowed(60)), pages={1}))
    stars = [x for x in meta["words"] if x["text"] == "*"]
    assert len(stars) == 12 and not any(x["outside_region"] for x in stars)
def test_narrow_without_lines_attaches_and_flags(operf_pdf, tmp_path):     # 41pt, 선 없음
    d = build_catalog(operf_pdf, tmp_path, FixtureLayout(narrowed(41)), pages={1}, line_tables=no_lines)
    meta, t = page1_meta(d), report(d)["tables"][0]
    stars = [x for x in meta["words"] if x["text"] == "*"]
    assert len(stars) == 12 and all(x["outside_region"] for x in stars) and t["outside_region_words"] == 12
    assert t["region_source"] == "layout" and t["pdf_lines_bbox_pt"] is None
    assert all(x["bbox_px"][0] >= 0 for x in stars)                   # 이미지가 그 *들을 포함한다
def test_far_words_stay_out(operf_pdf, tmp_path):                      # 60pt, 선 없음
    d = build_catalog(operf_pdf, tmp_path, FixtureLayout(narrowed(60)), pages={1}, line_tables=no_lines)
    assert "*" not in catalog(d)["tables"][0]["markers"]
    assert sum(u["text"] == "*" and u["beside_table"] == "p001_t0" for u in report(d)["uncovered_words"]) == 12


# ---- 8절 2단(고정 OCR 자료 + 실제 PDF 원문) ----
OPERF_HTML = json.loads((FIXTURES / "operf_2026q1_p1_table_ocr.json").read_text(encoding="utf-8"))[0]["block_content"]
STAR_ROWS = {"Affinity Asia Pacific Fund III": "2006", "Apax Europe VII": "2007", "Apax IX": "2016",
    "Apollo Investment Fund IX": "2018", "Apollo Investment Fund VIII": "2013", "Asia Opportunity Fund III": "2007",
    "Austin Ventures X": "2008", "Avista Capital Partners II": "2008", "BCI Growth IV": "1996", "BCI Growth V": "1999",
    "BDCM Opportunity Fund III": "2009", "BDCM Opportunity Fund IV": "2015"}
def data(cells): return [c for c in cells if c["row"] > 0]
def cell_lines(d): return [json.loads(x) for x in (d / "tables/p001_t0.cells.jsonl").read_text(encoding="utf-8").splitlines()]
def summary(d): return json.loads((d / "tables/p001_t0.summary.json").read_text(encoding="utf-8"))
def star_rows(cells):
    return {c["row_header"]: c["value"] for c in data(cells) if any(f["marker"] == "*" for f in c["footnotes"])}


@pytest.fixture(scope="module")
def page1_dir(tmp_path_factory):
    if not OPERF_PDF.exists():
        pytest.skip(f"OPERF PDF 없음: {OPERF_PDF}")
    return build_catalog(OPERF_PDF, tmp_path_factory.mktemp("p1"), FixtureLayout(operf_layout()), pages={1})
@pytest.fixture(scope="module")
def page1_cells(page1_dir):
    assert extract_cells(page1_dir, FixtureReader(OPERF_HTML)) == {"p001_t0": "written"}
    return cell_lines(page1_dir), summary(page1_dir), page1_meta(page1_dir)
def run_page1(pdf, tmp_path, layout, **kw):
    """1쪽만 1단·2단(고정 OCR). (셀 줄 목록, stage2)."""
    d = build_catalog(pdf, tmp_path, FixtureLayout(layout), pages={1}, **kw)
    extract_cells(d, FixtureReader(OPERF_HTML))
    return cell_lines(d), summary(d)["stage2"]


def test_grid_and_no_unmatched_data_cells(page1_cells):
    cells, summary, _ = page1_cells
    assert (summary["stage2"]["rows"], summary["stage2"]["cols"]) == (54, 8)
    assert {c["row"] for c in data(cells)} == set(range(1, 54))
    assert all(c["status"] in ("match", "mismatch") for c in data(cells))
    assert summary["stage2"]["col_conflicts"] == [] and not any(c["col_conflict"] for c in cells)
def test_star_footnotes_only_on_the_twelve_rows(page1_cells):
    starred = {c["row_header"]: c for c in data(page1_cells[0]) if any(f["marker"] == "*" for f in c["footnotes"])}
    assert {k: v["value"] for k, v in starred.items()} == STAR_ROWS
    assert all(v["col"] == 0 and v["footnotes"][0]["text"].startswith("Fund sold") for v in starred.values())
def test_match_means_equal_after_normalizing(page1_cells):
    assert all(normalize(c["value"]) == normalize(c["ocr_value"]) for c in page1_cells[0] if c["status"] == "match")
def test_money_keeps_dollar_sign(page1_cells):
    money = [c for c in data(page1_cells[0]) if "$" in c["value"]]
    assert len(money) > 150 and all(c["status"] == "match" and "$" not in c["ocr_value"] for c in money)
    first = next(c for c in money if (c["row"], c["col"]) == (1, 2))
    assert (first["value"], first["row_header"], first["col_header"]) == ("$50.0", "2000 Riverside Capital Appreciation Fund", "Capital Commitment")
def test_coordinates(page1_cells, page1_dir):
    cells, _, meta = page1_cells
    with Image.open(page1_dir / "tables/p001_t0.png") as im: width, height = im.size
    origin = tuple(meta["crop_origin_px"])
    spans = {}
    for c in data(cells):
        x0, y0, x1, y1 = c["bbox_px"]
        assert 0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height
        assert c["bbox_pt"] == pytest.approx(px_to_pt(tuple(c["bbox_px"]), origin, 200))
        lo, hi = spans.get(c["row"], (y0, y1)); spans[c["row"]] = (min(lo, y0), max(hi, y1))
    ordered = [spans[r] for r in sorted(spans)]
    assert all(a[1] <= b[0] + 0.5 for a, b in zip(ordered, ordered[1:]))      # 행끼리 세로로 겹치지 않는다
def test_stage1_is_unchanged_after_stage2(page1_cells, page1_dir):
    s, t = page1_cells[1], report(page1_dir)["tables"][0]
    assert list(s) == ["table_id", "stage1", "stage2"]
    assert s["stage1"] == {k: t[k] for k in ("region_source", "outside_region_words", "undefined_markers", "text_layer")}


def test_stage2_holds_when_lines_repair_the_region(operf_pdf, tmp_path):      # 60pt, 선 있음
    cells, s2 = run_page1(operf_pdf, tmp_path, narrowed(60))
    assert star_rows(cells) == STAR_ROWS and not any(c["outside_region"] for c in cells)
    assert s2["outside_region_cells"] == 0
def test_stage2_flags_attached_stars(operf_pdf, tmp_path):                    # 41pt, 선 없음
    cells, s2 = run_page1(operf_pdf, tmp_path, narrowed(41), line_tables=no_lines)
    assert star_rows(cells) == STAR_ROWS
    assert sum(c["outside_region"] for c in cells) == 12 and s2["outside_region_cells"] == 12


def test_superscript_markers_are_kept_for_review_but_not_counted_as_missing_amounts(page1_cells):
    _, summary, meta = page1_cells
    stage = summary["stage2"]
    markers = [w["bbox_px"] for w in meta["words"] if w["text"] == "1" and w["superscript"]]
    assert len(markers) == 2
    assert all(any(w["bbox_px"] == box for w in stage["unassigned_words"]) for box in markers)
    assert stage["coverage"]["unassigned_numbers"] == 0
