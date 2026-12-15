"""2단 전처리(선택): 표 이미지에 격자를 그려 모델이 행·열을 흔들림 없이 읽게 한다.

행 구분선은 이미지에서 찾아 테두리 끝에서 끝까지 잇고, 열 경계선은 원문 단어 사이의 빈 띠에 긋는다.
글자는 건드리지 않는다. 2026-12-12 OPERF 2026Q1 9쪽 시험에서 열 밀림이 사라졌다(code/ocr-compare/spike_rowlines.py).
cv2는 paddleocr가 설치한다.
"""
import cv2
import numpy as np

INK = 235      # 이보다 어두우면 잉크
MIN_LINE = 300  # 행 구분선으로 볼 최소 길이(픽셀, 200dpi)
MIN_GAP = 8    # 열 사이로 볼 최소 빈 폭(픽셀)
EDGE = 6       # 왼쪽 테두리와 글자 사이(픽셀)


def _row_line_rows(ink: np.ndarray) -> np.ndarray:
    """얇고 긴 가로선이 있는 y(불리언). 머리글 띠처럼 칠해진 면과 그 안의 글줄 사이는 뺀다."""
    long_runs = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, MIN_LINE), np.uint8))
    thick = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((8, 1), np.uint8))
    rows = (long_runs & (1 - thick)).any(axis=1).astype(np.uint8).reshape(-1, 1)
    band = (ink.mean(axis=1) > 0.8).astype(np.uint8).reshape(-1, 1)
    band = cv2.dilate(cv2.morphologyEx(band, cv2.MORPH_OPEN, np.ones((10, 1), np.uint8)), np.ones((9, 1), np.uint8))
    rows[band > 0] = 0
    return cv2.dilate(rows, np.ones((3, 1), np.uint8))[:, 0] > 0


def column_gaps(words: list[dict]) -> list[int]:
    """어느 원문 단어도 덮지 않는 세로 띠의 가운데 x. 표 양 끝 바깥은 넣지 않는다."""
    spans = sorted((w["bbox_px"][0], w["bbox_px"][2]) for w in words)
    gaps, reach = [], spans[0][1] if spans else 0
    for x0, x1 in spans[1:]:
        if x0 - reach >= MIN_GAP:
            gaps.append(round((reach + x0) / 2))
        reach = max(reach, x1)
    return gaps


def draw_grid(rgb: np.ndarray, words: list[dict]) -> np.ndarray:
    """격자를 그린 사본. 원문 단어가 없으면 열 경계선은 긋지 않는다(위치를 추정하지 않는다)."""
    ink = (cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY) < INK).astype(np.uint8)
    ys, xs = np.nonzero(ink)
    if not len(ys):
        return rgb
    h, w = rgb.shape[:2]
    x0, y0 = max(int(xs.min()) - EDGE, 0), max(int(ys.min()) - 2, 0)
    x1, y1 = min(int(xs.max()) + 2, w - 1), min(int(ys.max()) + 2, h - 1)
    out = rgb.copy()
    out[_row_line_rows(ink), x0:x1 + 1] = 0
    for x in column_gaps(words):
        cv2.line(out, (x, y0), (x, y1), (0, 0, 0), 2)
    cv2.rectangle(out, (x0, y0), (x1, y1), (0, 0, 0), 2)
    return out
