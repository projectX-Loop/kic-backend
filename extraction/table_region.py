"""표 영역 보강과 원문 단어 소속(설계서 6.5)."""
import dataclasses
from collections.abc import Sequence
from dataclasses import dataclass

from extraction.records import Bbox, Word, center, union

EDGE_PT = 2.0
GAP_PT = 20 * 72 / 200  # 7.2


def _area(b: Bbox) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _overlap(a: Bbox, b: Bbox) -> float:
    return _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def _overlaps(a: Bbox, b: Bbox) -> bool:
    """겹친 넓이가 0보다 크고 둘 중 작은 넓이의 절반 이상."""
    ov = _overlap(a, b)
    return ov > 0 and ov >= 0.5 * min(_area(a), _area(b))


def _match(layout_pt: Bbox, line_tables: Sequence[Bbox]) -> Bbox | None:
    """기준을 넘는 것 중 겹침이 가장 큰 하나."""
    hits = [t for t in line_tables if _overlaps(layout_pt, t)]
    return max(hits, key=lambda t: _overlap(layout_pt, t), default=None)


def merge_region(layout_pt: Bbox, line_tables: Sequence[Bbox]) -> tuple[Bbox, Bbox | None]:
    """(표 영역, 합친 PyMuPDF 표 또는 None)."""
    m = _match(layout_pt, line_tables)
    return (layout_pt, None) if m is None else (union([layout_pt, m]), m)


def merge_regions(layout_pts: Sequence[Bbox], line_tables: Sequence[Bbox]) -> list[tuple[Bbox, Bbox | None]]:
    """쪽의 표마다 merge_region. 단, 한 PyMuPDF 표에 레이아웃 표가 둘 이상 걸리면 그 표들은 합치지 않는다.

    위아래로 붙은 두 표를 PyMuPDF가 하나로 본 경우다. 합치면 두 표의 영역이 같아져 앞 표가 단어를 다 가져간다."""
    merged = [merge_region(lp, line_tables) for lp in layout_pts]
    hits = [m for _, m in merged]
    return [(lp, None) if m is not None and hits.count(m) > 1 else (region, m)
            for lp, (region, m) in zip(layout_pts, merged)]


def unmatched_line_tables(layout_tables: Sequence[Bbox], line_tables: Sequence[Bbox]) -> list[Bbox]:
    """겹치는 레이아웃 표가 하나도 없는 PyMuPDF 표(5.1 pdf_tables_without_layout)."""
    return [t for t in line_tables if not any(_overlaps(lt, t) for lt in layout_tables)]


@dataclass(frozen=True)
class PageAssignment:
    table_words: tuple[tuple[Word, ...], ...]
    block_words: tuple[tuple[Word, ...], ...]
    uncovered: tuple[tuple[Word, int | None], ...]


def _inside(p: tuple[float, float], b: Bbox, pad: float = 0.0) -> bool:
    return b[0] - pad <= p[0] <= b[2] + pad and b[1] - pad <= p[1] <= b[3] + pad


def _hgap(word: Bbox, table: Bbox) -> float:
    return max(table[0] - word[2], word[0] - table[2], 0.0)


def assign_words(words: Sequence[Word], tables: Sequence[Bbox], other_blocks: Sequence[Bbox]) -> PageAssignment:
    """규칙 1~5를 순서대로 적용. 한 단어는 정확히 한 곳에 든다."""
    table_words = [[] for _ in tables]
    block_words = [[] for _ in other_blocks]
    uncovered = []
    for word in words:
        c = center(word.bbox)
        # 1. 표 영역(여유 2pt) 안
        i = next((i for i, t in enumerate(tables) if _inside(c, t, EDGE_PT)), None)
        if i is not None:
            table_words[i].append(word)
            continue
        # 2. 다른 블록 안
        j = next((j for j, b in enumerate(other_blocks) if _inside(c, b)), None)
        if j is not None:
            block_words[j].append(word)
            continue
        # 3·4. 세로 중심이 표 세로 범위 안 — 가장 가까운 표
        level = [(_hgap(word.bbox, t), i) for i, t in enumerate(tables) if t[1] <= c[1] <= t[3]]
        if level:
            gap, i = min(level)
            if gap <= GAP_PT:
                table_words[i].append(dataclasses.replace(word, outside_region=True))
            else:
                uncovered.append((word, i))
            continue
        # 5. 나머지(표 위 줄도 위치로 제목을 추측하지 않고 여기 남는다)
        uncovered.append((word, None))
    return PageAssignment(
        tuple(map(tuple, table_words)),
        tuple(map(tuple, block_words)),
        tuple(uncovered),
    )
