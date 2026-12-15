"""2단(선택): 표 이미지를 본문 글줄 사이에서 세 조각으로 자르고, 조각별로 읽은 격자를 다시 잇는다.

둘째 조각부터 머리글 띠를 위에 다시 붙인다. 자르는 자리는 높이를 3등분한 지점에서 가장 가까운,
어느 원문 단어도 걸치지 않는 y다. 2026-12-13 OPERF 18쪽 시험과 같은 자르기(code/ocr-compare/spike_split.py).
"""
from dataclasses import replace

import numpy as np

from extraction.records import GridCell
from extraction.table_grid import grid_shape

PARTS = 3
INSET = 4  # 단어 상자는 줄 높이라 위아래 여유를 뺀다(픽셀, 200dpi)


def split_images(image: np.ndarray, words: list[dict], header_px: int) -> list[np.ndarray]:
    """조각 이미지들(위→아래). header_px는 머리글 띠의 끝 y. 본문 글줄 사이에 자를 곳이 없으면 빈 목록."""
    height = len(image)
    spans = [(int(w["bbox_px"][1]) + INSET, int(w["bbox_px"][3]) - INSET) for w in words]
    body = [s for s in spans if s[0] > header_px]
    if not body:
        return []
    covered = np.zeros(height + 1, bool)
    for a, b in spans:
        covered[a:b] = True
    # ponytail: 줄바꿈된 셀의 글줄 사이도 빈 띠라 거기서 잘릴 수 있다. 그런 표가 문제 되면 행선에서만 자른다
    free = np.flatnonzero(~covered)
    free = free[(free > min(a for a, _ in body)) & (free < max(b for _, b in body))]
    if not len(free):
        return []
    cuts = sorted({int(free[np.abs(free - height * i / PARTS).argmin()]) for i in range(1, PARTS)})
    bounds = [0, *cuts, height]
    return [image[a:b] if a == 0 else np.vstack((image[:header_px], image[a:b])) for a, b in zip(bounds, bounds[1:])]


def stitch(grids: list[list[GridCell]], depth: int) -> list[GridCell]:
    """조각 격자를 위에서부터 잇는다. 둘째 조각부터 반복된 머리글 depth행을 뺀다. 열 수가 다르면 ValueError."""
    shapes = [grid_shape(g) for g in grids]
    if len({cols for _, cols in shapes}) != 1:
        raise ValueError(f"조각의 열 수가 다르다: {[cols for _, cols in shapes]}")
    out, offset = [], 0
    for j, (g, (rows, _)) in enumerate(zip(grids, shapes)):
        skip = depth if j else 0
        out += [replace(c, row=c.row - skip + offset) for c in g if c.row >= skip]
        offset += rows - skip
    return out
