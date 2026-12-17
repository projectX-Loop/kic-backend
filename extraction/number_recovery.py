"""원문 좌표로 숫자 열을 검증하고, 행과 열이 확정되는 미배정 숫자만 연결한다."""
from collections import defaultdict
from dataclasses import dataclass, replace
from statistics import median

from extraction.cell_matcher import MatchedCell
from extraction.records import Bbox, GridCell, Word, center, group_lines, union
from extraction.text_normalizer import DASHES, fold, is_number, match_rule


@dataclass(frozen=True)
class _Band:
    left: float
    right: float
    alignment: int
    anchor: float
    tolerance: float

    def aligned(self, box: Bbox) -> bool:
        return abs(_axis(box, self.alignment) - self.anchor) <= self.tolerance


def _axis(box: Bbox, alignment: int) -> float:
    return (box[0], box[2], center(box)[0])[alignment]


def _band(boxes: list[Bbox]) -> _Band | None:
    """서로 다른 2행 이상, 과반이 글자 높이 절반 안에서 정렬된 축만 쓴다."""
    if len(boxes) < 2:
        return None
    tolerance = median(b[3] - b[1] for b in boxes) / 2
    best = None
    for axis in range(3):
        anchor = median(_axis(b, axis) for b in boxes)
        aligned = [b for b in boxes if abs(_axis(b, axis) - anchor) <= tolerance]
        if len(aligned) * 2 > len(boxes) and (best is None or len(aligned) > best[0]):
            left, _, right, _ = union(aligned)
            best = len(aligned), _Band(left, right, axis, anchor, tolerance)
    return best[1] if best else None


def _boundaries(bands: dict[int, _Band]) -> dict[int, float]:
    """이웃한 두 열 사이의 빈 띠만 경계로 삼는다. 키는 왼쪽 열 번호."""
    return {col: (band.right + bands[col + 1].left) / 2
            for col, band in sorted(bands.items())
            if col + 1 in bands and band.right < bands[col + 1].left}


def _crosses(col: int, box: Bbox, cuts: dict[int, float]) -> bool:
    return ((col - 1 in cuts and box[0] < cuts[col - 1])
            or (col in cuts and box[2] > cuts[col]))


def _same_row(row: int, line: list[Word], rows: dict[int, float], label: str) -> bool:
    """배정된 행은 같은 높이만, 통째로 빠진 행은 앞뒤 순서와 행 이름까지 확인한다."""
    y = center(line[0].bbox)[1]
    if row in rows:
        return abs(y - rows[row]) < (line[0].bbox[3] - line[0].bbox[1]) / 2
    if any((r - row) * (other_y - y) <= 0 for r, other_y in rows.items()):
        return False
    prefix = ""
    for w in line:
        if is_number(w.text) or w.text in DASHES:
            break
        prefix += fold(w.text)
    return bool(prefix and fold(label).startswith(prefix))


def _references(cells: list[MatchedCell], single: set[tuple[int, int]]):
    samples = defaultdict(list)
    heights = defaultdict(list)
    labels = {}
    amounts = {}
    for i, c in enumerate(cells):
        if (c.row, c.col) not in single:
            continue
        if c.col == 0:
            labels[c.row] = c.ocr_text
        if c.status == "match":
            heights[c.row].append(center(c.value_words[0].bbox)[1])
        if not is_number(c.ocr_text) and c.ocr_text not in DASHES:
            continue
        if c.value_words:
            box = union(w.bbox for w in c.value_words)
            amounts[i] = box
            if c.status == "match" and not any(w.outside_region for w in c.value_words):
                samples[c.col].append(box)

    bands = {col: b for col, boxes in samples.items() if (b := _band(boxes))}
    return bands, amounts, {r: median(ys) for r, ys in heights.items()}, labels


def _isolated(word: Word, line: list[Word]) -> bool:
    """부호·괄호·다른 숫자가 바로 옆에 있으면 한 조각만 복구하지 않는다."""
    x0, y0, x1, y1 = word.bbox
    for other in line:
        if other is word:
            continue
        gap = max(other.bbox[0] - x1, x0 - other.bbox[2])
        if gap <= (y1 - y0) / 2 and (is_number(other.text) or other.text in "-–—−+(),.%$"):
            return False
    return True


def _unique_pairs(cells, candidates):
    """한 행에 한 줄만 허용하고, 복구 후보끼리 순서가 뒤바뀌는 경우도 보류한다."""
    lines_by_row = defaultdict(set)
    rows_by_line = defaultdict(set)
    for i, options in candidates.items():
        for j, _ in options:
            lines_by_row[cells[i].row].add(j)
            rows_by_line[j].add(cells[i].row)
    pairs = {(r, j) for r, indices in lines_by_row.items() for j in indices}
    for i, options in candidates.items():
        r = cells[i].row
        j, w = options[0]
        if len(options) != 1 or len(lines_by_row[r]) != 1 or len(rows_by_line[j]) != 1:
            continue
        if all((r - other_r) * (j - other_j) >= 0 for other_r, other_j in pairs):
            yield i, w


def check_numbers(grid: list[GridCell], depth: int, cells: list[MatchedCell],
                  unassigned: list[Word], conflicts: list[int]) -> tuple[list[MatchedCell], list[Word], dict]:
    """복구 결과로 경계를 다시 학습하지 않는다. 원문 단어와 OCR 셀은 일대일이어야 한다."""
    single = {(c.row, c.col) for c in grid if c.row >= depth and c.colspan == c.rowspan == 1}
    bands, amounts, rows, labels = _references(cells, single)
    cuts = _boundaries(bands)
    violations = {(cells[i].row, cells[i].col) for i, box in amounts.items()
                  if _crosses(cells[i].col, box, cuts)}
    blocked = set(conflicts) | {col for _, col in violations}
    sources = group_lines([w for w in unassigned if not w.outside_region and not w.superscript])
    by_number = defaultdict(list)
    for j, line in enumerate(sources):
        for w in line:
            if is_number(w.text) and _isolated(w, line):
                by_number[fold(w.text)].append((j, w))
    candidates = defaultdict(list)
    for i, c in enumerate(cells):
        if (c.status != "unmatched" or (c.row, c.col) not in single or not is_number(c.ocr_text)
                or c.col in blocked or c.col not in bands):
            continue
        for j, w in by_number.get(fold(c.ocr_text), []):
            if (bands[c.col].aligned(w.bbox) and not _crosses(c.col, w.bbox, cuts)
                    and sum(b.aligned(w.bbox) for b in bands.values()) == 1
                    and _same_row(c.row, sources[j], rows, labels.get(c.row, ""))):
                candidates[i].append((j, w))

    result = list(cells)
    recovered, used = [], set()
    for i, w in _unique_pairs(cells, candidates):
        c = cells[i]
        result[i] = replace(c, status="match", value_words=(w,), rule=match_rule(c.ocr_text, w.text))
        recovered.append([c.row, c.col])
        used.add(id(w))
    audit = {"column_boundaries_px": [[col, col + 1, x] for col, x in cuts.items()],
             "column_violations": [list(pos) for pos in sorted(violations)], "recovered_numbers": recovered}
    return result, [w for w in unassigned if id(w) not in used], audit
