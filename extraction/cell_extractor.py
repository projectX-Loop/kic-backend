"""2단: 1단 표 파일 → 셀 줄 JSONL + 요약 stage2(설계서 5.3·5.4·7절). 읽지 못한 표의 셀은 지어내지 않는다."""
import hashlib
import json
import logging
import math
import re
import time
from collections.abc import Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path

import numpy as np
from PIL import Image

from extraction.cell_matcher import MatchedCell, match_cells, numeric_conflict
from extraction.grid_lines import draw_grid
from extraction.number_recovery import check_numbers
from extraction.records import GridCell, InputError, Word, px_to_pt, union
from extraction.table_grid import column_headers, grid_shape, parse_table_html
from extraction.table_reader import OCR_MODEL
from extraction.table_split import split_images, stitch
from extraction.text_normalizer import fold, is_number, match_rule

log = logging.getLogger(__name__)

REQUIRED = ("table_id", "page", "words", "crop_origin_px", "dpi", "footnotes", "document")
STATUSES = ("match", "mismatch", "unmatched", "no_text_layer")
_LETTER = re.compile(r"[A-Za-z가-힣]")
PAD = 6   # 칸 그림 둘레의 흰 여백(픽셀)
ZOOM = 3  # 칸 그림 확대 배율. 2026-12-13 실험(code/ocr-compare/score_boundaries.py의 cell_image)과 같다


def _read_json(path: Path, what: str):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise InputError(f"{what} 형식 오류: {path.name} ({e})") from e


def _load(tdir: Path, tid: str, path: Path) -> tuple[dict, Path, dict]:
    """(메타데이터, PNG 경로, 요약). 형식 오류·PNG 없음은 InputError."""
    meta = _read_json(path, "표 메타데이터")
    missing = [k for k in REQUIRED if k not in meta] if isinstance(meta, dict) else list(REQUIRED)
    if missing:
        raise InputError(f"표 메타데이터 형식 오류: {path.name} ({', '.join(missing)} 없음)")
    png = tdir / f"{tid}.png"
    if not png.is_file():
        raise InputError(f"표 이미지가 없다: {png.name}")
    spath = tdir / f"{tid}.summary.json"
    summary = _read_json(spath, "표 요약") if spath.exists() else {"table_id": tid}
    if not isinstance(summary, dict):
        raise InputError(f"표 요약 형식 오류: {spath.name} (객체가 아님)")
    return meta, png, summary


def _conflict_cols(cells: list[MatchedCell], spans: dict[tuple[int, int], int]) -> list[int]:
    """colspan 1인 match 셀의 열별 가로 범위가 이웃 열과 겹치는 열들(값 해석 없이 표시만)."""
    ranges: dict[int, tuple[float, float]] = {}
    for c in cells:
        if c.status == "match" and spans.get((c.row, c.col), 1) == 1:
            x0, _, x1, _ = union(x.bbox for x in c.value_words)
            lo, hi = ranges.get(c.col, (x0, x1))
            ranges[c.col] = (min(lo, x0), max(hi, x1))
    cols = sorted(ranges)
    bad = set()
    for a, b in zip(cols, cols[1:]):
        if ranges[a][1] > ranges[b][0]:
            bad |= {a, b}
    return sorted(bad)


def _cell_image(image: np.ndarray, box) -> np.ndarray:
    """칸의 원문 단어 상자를 잘라(그림 밖은 버린다) 흰 여백을 두르고 ZOOM배로 키운다."""
    x0, y0 = (max(0, math.floor(v)) for v in box[:2])
    x1, y1 = (math.ceil(v) for v in box[2:])
    im = Image.fromarray(np.pad(image[y0:y1, x0:x1], ((PAD, PAD), (PAD, PAD), (0, 0)), constant_values=255))
    return np.asarray(im.resize((im.width * ZOOM, im.height * ZOOM), Image.Resampling.LANCZOS))


def _coverage(grid: list[GridCell], depth: int, lines: list[dict], unassigned: list[Word],
              unsafe: set[tuple[int, int]], has_words: bool) -> dict:
    """명시적 공백과 병합 범위 밖의 구멍을 구분하고 원문 숫자 누락 후보를 알린다."""
    rows, cols = grid_shape(grid)
    occupied = {(c.row + i, c.col + j) for c in grid for i in range(c.rowspan) for j in range(c.colspan)}
    missing = [[r, c] for r in range(rows) for c in range(cols) if (r, c) not in occupied]
    blanks = [[c.row, c.col] for c in grid if not c.text.strip()]
    numbers = sum(is_number(w.text) for w in unassigned if not w.superscript)
    header_only = (depth > 1 or any(c.header for c in grid)) and not any(x["row"] >= depth for x in lines)
    uncertain = any(not _clean(x) for x in lines if x["row"] >= depth)
    leftover = any(any(ch.isalnum() for ch in w.text) for w in unassigned)
    status = "review" if missing or unsafe or leftover or uncertain or header_only else "ok"
    return {"status": status if has_words else "unverifiable", "header_rows": depth,
            "header_only": header_only, "missing_cells": missing, "blank_cells": blanks, "unassigned_numbers": numbers,
            "numeric_conflicts": [list(pos) for pos in sorted(unsafe)]}


def _cell_lines(meta: dict, grid: list[GridCell], reread: dict[tuple[int, int], str] | None = None
                ) -> tuple[list[dict], dict]:
    """(셀 줄들, stage2에서 rows·cols·시간을 뺀 나머지). reread는 {(행, 열): mismatch 칸만 잘라 다시 읽은 글}."""
    words = [Word(x["text"], tuple(x["bbox_px"]), x["superscript"], 0.0, x["outside_region"])
             for x in meta["words"]]
    notes = {f["marker"]: f["text"] for f in meta["footnotes"]}
    if words:
        cells, unassigned = match_cells(grid, words, notes)
    else:  # 원문 없음(7절): 맞추지 않고 OCR 값만
        cells = [MatchedCell(c.row, c.col, c.text, "no_text_layer", (), ()) for c in grid if c.text.strip()]
        unassigned = []

    depth, heads = column_headers(grid)
    spans = {(c.row, c.col): c.colspan for c in grid}
    cells, unassigned, audit = check_numbers(grid, depth, cells, unassigned, _conflict_cols(cells, spans))
    violations = {tuple(pos) for pos in audit["column_violations"]}
    unsafe = {(c.row, c.col) for c in cells if numeric_conflict(c.value_words)}
    values = {(c.row, c.col): " ".join(x.text for x in c.value_words) or c.ocr_text for c in cells}
    row_header: dict[int, str] = {}
    for (r, _), v in sorted(values.items()):
        if r not in row_header and _LETTER.search(v):
            row_header[r] = v

    conflicts = _conflict_cols(cells, spans)
    # 다시 읽기로 match로 올릴 칸(자리 → 올린 셀). 단어 상자를 잘라 읽으면 그 단어가 나오는 것이 당연하므로 "다시 읽은 글이
    # 원문과 같다"만으로는 단어가 제 칸에 배정됐는지 알 수 없다. 그래서 표 읽기 글과 원문의 글자 수가 같을 때(글자를 바꿔
    # 읽었을 뿐일 때)만 올린다: 줄바꿈된 칸의 한 줄만 배정됐거나 빠진 열의 단어가 붙은 칸은 길이가 다르다.
    # 합친 칸과 이미 충돌 중인 열의 칸은 열 충돌 검사가 걸러 주지 못하므로 올리지 않는다
    ups = {}
    for i, c in enumerate(cells):
        v, again = values[c.row, c.col], (reread or {}).get((c.row, c.col), "")
        rule = (c.status == "mismatch" and (c.row, c.col) not in unsafe and (c.row, c.col) not in violations
                and spans.get((c.row, c.col), 1) == 1 and c.col not in conflicts
                and len(fold(c.ocr_text)) == len(fold(v)) and again.strip() and match_rule(again, v))
        if rule:
            ups[i] = replace(c, status="match", rule=rule)

    def raised() -> list[MatchedCell]:
        return [ups.get(i, c) for i, c in enumerate(cells)]

    # 한꺼번에 올려 보고 새로 충돌이 생긴 열의 후보는 모두 버린다(하나씩 보면 판정이 순서에 달라진다). 새 충돌에는
    # 후보가 든 열이 꼭 끼어 있어 돌 때마다 후보가 줄어든다
    while bad := set(_conflict_cols(raised(), spans)) - set(conflicts):
        ups = {i: u for i, u in ups.items() if u.col not in bad}
    cells, confirmed = raised(), len(ups)
    doc, origin, dpi = meta["document"], tuple(meta["crop_origin_px"]), meta["dpi"]
    lines = []
    for c in cells:
        box = union(x.bbox for x in c.value_words) if c.value_words else None
        lines.append({
            "doc_id": doc["id"], "version": doc["version"], "table_id": meta["table_id"], "page": meta["page"],
            "row": c.row, "col": c.col, "row_header": row_header.get(c.row),
            "col_header": " / ".join(heads[c.row, c.col]) or None,
            "value": values[c.row, c.col], "ocr_value": c.ocr_text,
            "reread_value": (reread or {}).get((c.row, c.col)), "status": c.status, "match_rule": c.rule,
            "footnotes": [{"marker": m, "text": notes[m]} for m in dict.fromkeys(x.text for x in c.marker_words)],
            "outside_region": any(x.outside_region for x in c.value_words + c.marker_words),
            "col_conflict": c.col in conflicts or (c.row, c.col) in violations,
            "bbox_px": None if box is None else list(box),
            "bbox_pt": None if box is None else list(px_to_pt(box, origin, dpi)),
            "col_header_path": heads[c.row, c.col],
        })
    counts = dict.fromkeys(STATUSES, 0)
    for x in lines:
        counts[x["status"]] += 1
    rest = {"counts": counts, "outside_region_cells": sum(x["outside_region"] for x in lines),
            "col_conflicts": sorted(set(conflicts) | {col for _, col in violations}),
            "unassigned_words": [{"text": x.text, "bbox_px": list(x.bbox)} for x in unassigned],
            "reread": None if reread is None else {"cells": len(reread), "matched": confirmed}}
    rest["coverage"] = _coverage(grid, depth, lines, unassigned, unsafe, bool(words))
    rest["coverage"].update(audit)
    return lines, rest


def _clean(line: dict) -> bool:
    return line["status"] == "match" and not line["col_conflict"]


def _mid(box) -> float:
    return (box[1] + box[3]) / 2


def _body_ok(lines: list[dict], rest: dict, depth: int, header_px: int) -> bool:
    """본문 칸이 모두 원문과 맞고 열 충돌이 없으며, 본문에 배정 안 된 원문 단어가 없다."""
    return (all(_clean(x) for x in lines if x["row"] >= depth)
            and not any(_mid(u["bbox_px"]) > header_px for u in rest["unassigned_words"]))


def _retry_split(meta: dict, image: np.ndarray, grid: list[GridCell], lines: list[dict], rest: dict,
                 read, ruled: bool) -> tuple[list[GridCell], list[dict], dict, dict]:
    """통째로 읽은 본문이 원문과 어긋나면 세 조각으로 다시 읽는다. 먼저 그림 그대로, 그래도 본문이 어긋나면
    격자선을 그린 그림으로(ruled면 image에 이미 그려져 있어 한 번만). 원문과 맞고 열 충돌 없는 칸이 가장 많은 결과를 낸다.
    (격자, 셀 줄, 나머지, 요약의 split). 조각에도 같은 머리글 그림이 붙으므로 머리글만 어긋난 표는 다시 읽지 않는다.
    2026-12-15 OPERF 2026Q1 9쪽 실행(VL 1.8): 통째로만 3,527칸 → 3,610칸. 7쪽을 다시 읽어 5쪽에서 조각을 썼다.
    격자선 조각이 둘째인 까닭: VL 1.8에서 격자선은 OPERF(7,232 → 7,181칸)와 FinTabNet(97.58 → 92.50%)에서 손해였다."""
    depth = rest["coverage"]["header_rows"]
    tops = [x["bbox_px"][1] for x in lines if x["row"] == depth and x["bbox_px"]]
    if not tops:  # 원문이 없거나 첫 본문 줄이 안 맞았다. 그 아래에서 자르면 첫 줄이 머리글 띠에 섞여 조각마다 되풀이된다
        return grid, lines, rest, {"used": False, "reason": "첫 본문 줄이 원문과 맞지 않아 머리글이 어디서 끝나는지 모른다"}
    # ponytail: 머리글 끝 = OCR 첫 본문 줄과 짝지어진 원문 글줄의 위. 통째 읽기가 원문 첫 줄을 통째로 빠뜨려
    # 둘째 줄과 짝지어지면 띠가 한 줄 길어진다. 그런 표가 나오면 1단에서 머리글 높이를 재서 메타데이터에 넣는다
    header_px = int(min(w["bbox_px"][1] for w in meta["words"] if _mid(w["bbox_px"]) > min(tops))) - 2
    if _body_ok(lines, rest, depth, header_px):
        return grid, lines, rest, {"used": False, "reason": "본문이 원문과 맞는다"}
    pieces = len(split_images(image, meta["words"], header_px))  # 자르는 자리는 원문 단어로 정해져 두 그림에서 같다
    if not pieces:
        return grid, lines, rest, {"used": False, "reason": "본문 글줄 사이에 자를 곳이 없다"}
    best, top = (grid, lines, rest), sum(map(_clean, lines))
    info = {"used": False, "pieces": pieces, "match_plain": top}

    def better(picture: np.ndarray, count: str, why: str) -> bool:
        """picture를 조각내 읽은 결과가 지금까지보다 많이 맞으면 그것으로 바꾼다."""
        nonlocal best, top
        try:
            g = stitch([parse_table_html(read(p)) for p in split_images(picture, meta["words"], header_px)], depth)
        except InputError:
            raise
        except Exception as e:  # 열 수가 다르면(ValueError) 추측해 맞추지 않는다. 모델이 실패해도 지금까지의 결과는 살린다
            info[why] = str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {e}"
            return False
        ls, rs = _cell_lines(meta, g)
        info[count] = n = sum(map(_clean, ls))
        if n <= top:
            return False
        best, top = (g, ls, rs), n
        return True

    info["used"] = better(image, "match_split", "reason")
    # ponytail: 숨은 글자처럼 끝내 맞을 수 없는 표도 매번 격자선 조각까지 읽는다. 시간이 문제면 원인별로 건너뛴다
    if not ruled and not _body_ok(best[1], best[2], depth, header_px):
        info["grid"] = better(draw_grid(image, meta["words"]), "match_grid", "reason_grid")
        info["used"] = info["used"] or info["grid"]
    return *best, info


def _write_summary(path: Path, summary: dict, stage2: dict) -> None:
    """stage1 등 기존 내용은 그대로 두고 stage2만 바꾼다."""
    summary.pop("stage2", None)
    summary["stage2"] = stage2
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")


def _complete_output(out: Path, summary: dict) -> bool:
    if not out.is_file() or not out.stat().st_size:
        return False
    stage = summary.get("stage2") or {}
    digest = stage.get("coverage", {}).get("cells_sha256")
    if digest:
        return hashlib.sha256(out.read_bytes()).hexdigest() == digest
    # 이전 형식은 자동으로 덮어쓰지 않고 저장한 셀 수와 줄 수를 대조한다.
    counts = stage.get("counts", {})
    return len(out.read_bytes().splitlines()) == sum(counts.values())


def _extract_one(tdir: Path, tid: str, meta: dict, png: Path, summary: dict, reader, force: bool,
                 grid_lines: bool, retry_split: bool, reread: bool) -> str:
    out, spath = tdir / f"{tid}.cells.jsonl", tdir / f"{tid}.summary.json"
    if not force and _complete_output(out, summary):
        log.info("%s: %s가 이미 있어 건너뛴다(다시 만들려면 --force)", tid, out.name)
        return "skipped"
    t0, seconds, split = time.perf_counter(), 0.0, None

    def timed(method: str, img: np.ndarray) -> str:
        nonlocal seconds
        start = time.perf_counter()
        try:
            return getattr(reader, method)(img)
        finally:
            seconds += time.perf_counter() - start

    read = partial(timed, "read")
    try:
        with Image.open(png) as im:
            image = raw = np.asarray(im.convert("RGB"))
        if grid_lines:  # 저장된 표 이미지는 그대로 두고 모델에 넘기는 사본에만 그린다
            image = draw_grid(image, meta["words"])
        grid = parse_table_html(read(image))
        lines, rest = _cell_lines(meta, grid)
        if retry_split:  # 격자를 그렸으면 그린 그림을 자른다
            grid, lines, rest, split = _retry_split(meta, image, grid, lines, rest, read, grid_lines)
        if reread:  # 원문과 다른 칸만, 격자선을 그리지 않은 원본에서 잘라 글자로 다시 읽는다
            try:
                texts = {(x["row"], x["col"]): timed("read_text", _cell_image(raw, x["bbox_px"]))
                         for x in lines if x["status"] == "mismatch"}
            except InputError:
                raise
            except Exception as e:  # 다시 읽기는 보정일 뿐이다: 실패하면 표 읽기 결과를 그대로 낸다(칸은 mismatch로 남는다)
                rest["reread"] = {"error": f"{type(e).__name__}: {e}"}
                log.warning("%s: 칸을 다시 읽지 못해 표 읽기 결과만 낸다 (%s)", tid, rest["reread"]["error"])
            else:
                lines, rest = _cell_lines(meta, grid, texts)
        rows, cols = grid_shape(grid)
        if not lines:
            raise ValueError("추출한 셀이 없다")
        if rest["coverage"]["status"] != "ok":
            log.warning("%s: 누락 검증 %s (stage2.coverage 참조)", tid, rest["coverage"]["status"])
    except InputError:
        raise  # 입력 오류(모델 폴더 없음 등)는 실행을 끝낸다
    except Exception as e:  # 표 하나의 실패는 기록하고 다음 표로(7절 2)
        reason = f"{type(e).__name__}: {e}"
        out.unlink(missing_ok=True)  # --force로 다시 돌려 실패하면 옛 셀 줄을 남기지 않는다
        _write_summary(spath, summary, {"error": reason})
        log.exception("%s: 표를 읽지 못했다", tid)
        return f"error: {reason}"
    data = "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines).encode("utf-8")
    out.write_bytes(data)
    rest["coverage"]["cells_sha256"] = hashlib.sha256(data).hexdigest()
    _write_summary(spath, summary, {"rows": rows, "cols": cols, "ocr_model": getattr(reader, "model_name", OCR_MODEL),
                                    "predict_seconds": seconds, "grid_lines": grid_lines, "split": split,
                                    "reread": rest.pop("reread"), **rest})
    log.info("%s %.2f초 (셀 %d개, 표 읽기 %.2f초)", tid, time.perf_counter() - t0, len(lines), seconds)
    return "written"


def extract_cells(doc_dir: Path, reader, *, tables: Sequence[str] | None = None,
                  force: bool = False, grid_lines: bool = False, retry_split: bool = True,
                  reread: bool = True) -> dict[str, str]:
    """table_id → "written" | "skipped" | "error: <사유>". 입력 오류는 처리 전에 모두 확인한다.
    읽는 순서(2026-12-15 설계): 통째로 → 본문이 원문과 어긋나면 세 조각으로(retry_split) → 남은 mismatch 칸만 잘라서(reread).
    grid_lines는 처음부터 격자선을 그려 읽힌다."""
    tdir = Path(doc_dir) / "tables"
    paths = {p.name[:-5]: p for p in sorted(tdir.glob("*.json")) if not p.name.endswith(".summary.json")}
    if not paths:
        raise InputError(f"표 메타데이터가 없다: {tdir}")
    if tables is not None:
        missing = [t for t in tables if t not in paths]
        if missing:
            raise InputError(f"없는 표: {', '.join(missing)}")
        paths = {t: paths[t] for t in tables}
    jobs = [(tid, *_load(tdir, tid, p)) for tid, p in paths.items()]
    return {tid: _extract_one(tdir, tid, meta, png, summary, reader, force, grid_lines, retry_split, reread)
            for tid, meta, png, summary in jobs}
