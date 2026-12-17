"""공용 자료 구조와 좌표 도구."""
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

Bbox = tuple[float, float, float, float]


class InputError(Exception):
    """사유를 밝히고 끝낼 입력 오류."""


@dataclass(frozen=True)
class Word:
    text: str
    bbox: Bbox  # 단위는 쓰는 곳이 정한다(pt 또는 표 이미지 픽셀)
    superscript: bool
    size: float
    outside_region: bool = False


@dataclass(frozen=True)
class LayoutBox:
    label: str
    score: float
    bbox: Bbox  # 쪽 이미지(200dpi) 픽셀


@dataclass(frozen=True)
class Footnote:
    marker: str
    text: str
    page: int
    bbox_pt: Bbox


@dataclass(frozen=True)
class GridCell:
    row: int
    col: int
    text: str
    rowspan: int = 1
    colspan: int = 1
    header: bool = False


def pt_to_px(bbox_pt: Bbox, origin_px: tuple[int, int], dpi: int) -> Bbox:
    """쪽 포인트 → 표 이미지 픽셀."""
    ox, oy = origin_px
    x0, y0, x1, y1 = (v * dpi / 72 for v in bbox_pt)
    return (x0 - ox, y0 - oy, x1 - ox, y1 - oy)


def px_to_pt(bbox_px: Bbox, origin_px: tuple[int, int], dpi: int) -> Bbox:
    """표 이미지 픽셀 → 쪽 포인트: (픽셀 + crop_origin_px) × 72 / dpi."""
    ox, oy = origin_px
    x0, y0, x1, y1 = bbox_px
    return tuple(v * 72 / dpi for v in (x0 + ox, y0 + oy, x1 + ox, y1 + oy))


def union(boxes: Iterable[Bbox]) -> Bbox:
    x0s, y0s, x1s, y1s = zip(*boxes)
    return (min(x0s), min(y0s), max(x1s), max(y1s))


def center(bbox: Bbox) -> tuple[float, float]:
    return ((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2)


def _height(word: Word) -> float:
    return word.bbox[3] - word.bbox[1]


def group_lines(words: Sequence[Word]) -> list[list[Word]]:
    """세로 중심이 줄 첫 단어와 0.5 × 작은 높이 미만으로 떨어지면 같은 줄."""
    lines: list[list[Word]] = []
    for word in sorted(words, key=lambda w: center(w.bbox)[1]):
        if lines:
            first = lines[-1][0]
            gap = abs(center(word.bbox)[1] - center(first.bbox)[1])
            if gap < 0.5 * min(_height(word), _height(first)):
                lines[-1].append(word)
                continue
        lines.append([word])
    return [sorted(line, key=lambda w: w.bbox[0]) for line in lines]
