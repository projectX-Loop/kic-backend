"""실제 모델이 필요한 통합 시험. `-m gpu`로만 돈다."""
import json

import pytest
from conftest import REPO

from extraction.catalog_builder import build_catalog
from extraction.cell_extractor import extract_cells
from extraction.document_loader import open_pdf, render_page
from extraction.records import px_to_pt
from extraction.text_normalizer import normalize

pytestmark = pytest.mark.gpu


def test_layout_finds_one_table_on_page1(operf_pdf):
    from extraction.layout_detector import LayoutDetector
    with open_pdf(operf_pdf) as doc: boxes = LayoutDetector().detect(render_page(doc[0]))
    tables = [b for b in boxes if b.label == "table"]
    assert len(tables) == 1 and tables[0].bbox == pytest.approx((93, 278, 1569, 2034), abs=3)
    assert any("title" in b.label for b in boxes)      # 기준값 0.3이 실제로 들어갔는지


def test_page1_end_to_end(operf_pdf, tmp_path):        # 8절 마지막 문단: 구조와 다섯째·일곱째 조건만
    from extraction.layout_detector import LayoutDetector
    from extraction.__main__ import MODEL_DIRS
    from extraction.table_reader import TableReader
    d = build_catalog(operf_pdf, tmp_path, LayoutDetector(), pages={1})
    assert extract_cells(d, TableReader(MODEL_DIRS["1.8"])) == {"p001_t0": "written"}
    cells = [json.loads(x) for x in (d / "tables/p001_t0.cells.jsonl").read_text(encoding="utf-8").splitlines()]
    summary = json.loads((d / "tables/p001_t0.summary.json").read_text(encoding="utf-8"))["stage2"]
    print("stage2:", {k: summary[k] for k in ("rows", "cols", "ocr_model", "predict_seconds", "split", "reread", "counts",
                                              "outside_region_cells")},
          "unassigned", len(summary["unassigned_words"]))
    assert (summary["rows"], summary["cols"]) == (54, 8)
    # 다시 읽어 올린 칸은 표 읽기 글(ocr_value)이 아니라 다시 읽은 글이 원문과 같다
    assert all(normalize(c["value"]) == normalize(c["reread_value"] or c["ocr_value"])
               for c in cells if c["status"] == "match")
    assert all(c["bbox_pt"] == pytest.approx(px_to_pt(tuple(c["bbox_px"]), (73, 258), 200)) for c in cells if c["bbox_px"])
