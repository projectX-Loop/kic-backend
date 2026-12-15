"""1단: PDF 한 건 → catalog.json·ocr_report.json + 표 이미지·메타데이터·요약(설계서 5.1·5.1.1·5.2·5.4·6절)."""
import json
import logging
import shutil
import time
from collections.abc import Callable, Collection, Sequence
from datetime import datetime
from pathlib import Path

import pymupdf
from PIL import Image

from extraction import document_loader
from extraction.document_loader import file_sha256, open_pdf, page_words, render_page
from extraction.footnote_finder import find_definitions, table_markers
from extraction.layout_detector import LAYOUT_MODEL
from extraction.records import Bbox, InputError, Word, center, group_lines, pt_to_px, union
from extraction.table_region import assign_words, merge_region, unmatched_line_tables

log = logging.getLogger(__name__)

DPI, PADDING_PX = 200, 20


def _to_pt(b: Bbox) -> Bbox:
    return tuple(v * 72 / DPI for v in b)


def _join(words: Sequence[Word]) -> str | None:
    return " ".join(w.text for ln in group_lines(words) for w in ln) or None


def _table_id(page: int, i: int) -> str:
    return f"p{page:03d}_t{i}"


def _write_json(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def build_catalog(pdf_path: Path, out_root: Path, detector, *, version: int = 1, as_of: str | None = None,
                  pages: Collection[int] | None = None,
                  line_tables: Callable[[pymupdf.Page], list[Bbox]] = document_loader.line_table_bboxes) -> Path:
    """문서 출력 폴더 <out_root>/<document.id>_v<version>를 돌려준다. 이미 있으면 InputError."""
    pdf_path = Path(pdf_path)
    with open_pdf(pdf_path) as doc:
        n = doc.page_count
        if pages is not None:
            bad = sorted(p for p in pages if not 1 <= p <= n)
            if bad:
                raise InputError(f"쪽 범위를 벗어났다: {bad} (쪽 수 {n})")
        out = Path(out_root) / f"{pdf_path.stem}_v{version}"
        if out.exists():
            raise InputError(f"출력 폴더가 이미 있다: {out}")
        document = {
            "id": pdf_path.stem, "version": version, "source_path": pdf_path.as_posix(),
            "sha256": file_sha256(pdf_path), "page_count": n, "as_of": as_of,
            "extracted_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "layout_model": LAYOUT_MODEL, "dpi": DPI,
        }

        footnote_blocks, tables, without_layout, uncovered = [], [], [], []
        # 레이아웃 검출·단어 소속은 pages와 무관하게 전 쪽에 돈다(6절 3).
        for page_no in range(1, n + 1):
            t0 = time.perf_counter()
            page = doc[page_no - 1]
            # 이미지는 회전 적용, rawdict는 회전 전 좌표라 어긋난다 → 메모리에서만 회전을 내용에 반영(원본 파일 불변)
            page.remove_rotation()
            image = render_page(page, DPI)
            boxes = detector.detect(image)
            table_boxes = sorted((b for b in boxes if b.label == "table"), key=lambda b: b.bbox[1])
            others = [b for b in boxes if b.label != "table"]
            layout_pts = [_to_pt(b.bbox) for b in table_boxes]
            other_pts = [_to_pt(b.bbox) for b in others]
            lines = line_tables(page)
            merged = [merge_region(lp, lines) for lp in layout_pts]
            regions = [m[0] for m in merged]
            words = page_words(page)
            a = assign_words(words, regions, other_pts)

            without_layout += [{"page": page_no, "bbox_pt": list(b)} for b in unmatched_line_tables(layout_pts, lines)]
            # 각주·제목이 아닌 블록의 단어는 의도적으로 저장하지 않는다(설계서 2절 비목표, 6.5 규칙 2)
            footnote_blocks += [(page_no, a.block_words[j]) for j, b in enumerate(others) if "footnote" in b.label]
            uncovered += [(page_no, wd, None if i is None else _table_id(page_no, i)) for wd, i in a.uncovered]

            for i, (region, line_pt) in enumerate(merged):
                # 제목: 앞 표와 이 표 사이의 제목 블록 중 가장 가까운 것. 없으면 null(위치로 추측하지 않음)
                top = regions[i - 1][3] if i else float("-inf")
                title_blocks = [j for j, b in enumerate(others)
                                if "title" in b.label and top < center(other_pts[j])[1] < region[1]]
                title = None
                if title_blocks:
                    title = _join(a.block_words[max(title_blocks, key=lambda j: other_pts[j][3])])

                table_words = a.table_words[i]
                t = {"table_id": _table_id(page_no, i), "page": page_no, "region": region,
                     "layout_pt": layout_pts[i], "line_pt": line_pt, "title": title,
                     "words": table_words, "text_layer": bool(words)}
                if pages is None or page_no in pages:
                    # 자르기: 붙인 단어까지 넓혀 반올림 → 여백 → 쪽 경계에서 자름
                    attached = [wd.bbox for wd in table_words if wd.outside_region]
                    x0, y0, x1, y1 = (round(v * DPI / 72) for v in union([region, *attached]))
                    h, w = image.shape[:2]
                    cx0, cy0 = max(0, x0 - PADDING_PX), max(0, y0 - PADDING_PX)
                    cx1, cy1 = min(w, x1 + PADDING_PX), min(h, y1 + PADDING_PX)
                    t["origin"] = (cx0, cy0)
                    t["crop"] = image[cy0:cy1, cx0:cx1]
                tables.append(t)
            log.info("%d쪽 %.2f초 (표 %d개)", page_no, time.perf_counter() - t0, len(merged))

    footnotes = find_definitions(footnote_blocks)
    defined = [f.marker for f in footnotes]
    text_of = {f.marker: f.text for f in footnotes}

    # 폴더가 이미 있으면 위에서 InputError로 끝나고, 그사이 생겼으면 mkdir가 FileExistsError를 낸다(try 밖)
    # → 아래 rmtree는 이 실행이 방금 만든 폴더에만 닿는다
    out.mkdir(parents=True)
    try:
        (out / "tables").mkdir()
        entries, checks = [], []
        for index, t in enumerate(tables):
            if "crop" not in t:
                continue
            tid, crop = t["table_id"], t["crop"]
            found, undefined = table_markers(t["words"], defined)
            markers = [m for m in defined if m in found]  # footnotes 정의 순
            entry = {"table_id": tid, "page": t["page"], "bbox_pt": list(t["region"]),
                     "image": f"tables/{tid}.png", "title": t["title"], "markers": markers}
            # 표 단위 위험 항목: ocr_report.json과 요약 stage1에 같은 값(5.1.1·5.4)
            stage1 = {
                "region_source": "layout" if t["line_pt"] is None else "layout+pdf_lines",
                "outside_region_words": sum(wd.outside_region for wd in t["words"]),
                "undefined_markers": undefined,
                "text_layer": t["text_layer"],
            }
            check = {
                "table_id": tid, "table_index": index, "image_size_px": [crop.shape[1], crop.shape[0]],
                "region_source": stage1["region_source"],
                "layout_bbox_pt": list(t["layout_pt"]),
                "pdf_lines_bbox_pt": None if t["line_pt"] is None else list(t["line_pt"]),
                **{k: stage1[k] for k in ("outside_region_words", "undefined_markers", "text_layer")},
            }
            meta = {
                "document": {k: document[k] for k in ("id", "version", "sha256", "source_path")},
                **entry, "dpi": DPI, "padding_px": PADDING_PX, "crop_origin_px": list(t["origin"]),
                "footnotes": [{"marker": m, "text": text_of[m]} for m in markers],
                "words": [{"text": wd.text, "bbox_px": list(pt_to_px(wd.bbox, t["origin"], DPI)),
                           "superscript": wd.superscript, "outside_region": wd.outside_region} for wd in t["words"]],
            }
            Image.fromarray(crop).save(out / entry["image"])
            _write_json(out / f"tables/{tid}.json", meta)
            _write_json(out / f"tables/{tid}.summary.json", {"table_id": tid, "stage1": stage1})
            entries.append(entry)
            checks.append(check)

        _write_json(out / "catalog.json", {
            "document": {k: document[k] for k in ("id", "version", "source_path", "page_count", "as_of")},
            "footnotes": [{"marker": f.marker, "text": f.text} for f in footnotes],
            "tables": entries,
        })
        _write_json(out / "ocr_report.json", {
            "document": {k: document[k] for k in ("id", "version", "sha256", "extracted_at", "layout_model", "dpi")},
            "footnotes": [{"marker": f.marker, "page": f.page, "bbox_pt": list(f.bbox_pt)} for f in footnotes],
            "tables": checks,
            "pdf_tables_without_layout": without_layout,
            "uncovered_words": [{"page": p, "text": wd.text, "bbox_pt": list(wd.bbox), "beside_table": b}
                                for p, wd, b in uncovered],
        })
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)  # catalog.json 없는 반쪽 폴더를 남기지 않는다
        raise
    return out
