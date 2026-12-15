"""뒤 과제들이 함께 쓰는 시험 도구."""
import json
from pathlib import Path

import pymupdf
import pytest

from extraction.records import LayoutBox, Word

REPO = Path(__file__).resolve().parents[4]  # kic-backend를 담은 작업 폴더. 없으면 OPERF 시험은 건너뛴다
OPERF_PDF = REPO / "데이터/02_OPERF/OPERF_PE_Portfolio_2026Q1.pdf"
FIXTURES = Path(__file__).parent / "fixtures"


def w(text, x, y, *, width=None, height=10.0, sup=False, size=8.0, outside=False) -> Word:
    """시험용 단어. 너비를 안 주면 글자당 6."""
    return Word(text, (x, y, x + (width or 6 * len(text)), y + height), sup, size, outside)


def make_pdf(path: Path, pages: list[list[tuple[float, float, str]]]) -> Path:
    """쪽마다 (x, y, 글)을 넣은 PDF. 빈 목록이면 글자 없는 쪽."""
    doc = pymupdf.open()
    for items in pages:
        page = doc.new_page()
        for x, y, text in items:
            page.insert_text((x, y), text)
    doc.save(path)
    doc.close()
    return path


class FixtureLayout:
    """레이아웃 검출 대역. 호출 순서대로 쪽 결과를 낸다."""

    def __init__(self, pages: list[list[LayoutBox]]):
        self._pages = iter(pages)

    def detect(self, image) -> list[LayoutBox]:
        return next(self._pages)


class FixtureReader:
    """표 읽기 대역. 주어진 HTML을 내거나, 예외면 그것을 낸다."""

    def __init__(self, html_or_exception):
        self._out = html_or_exception

    def read(self, image) -> str:
        if isinstance(self._out, Exception):
            raise self._out
        return self._out

    def read_text(self, image) -> str:
        return ""                       # 다시 읽어도 원문과 같지 않다: 칸 상태가 바뀌지 않는다


def operf_layout() -> list[list[LayoutBox]]:
    """OPERF 9쪽 레이아웃 원출력(200dpi 픽셀)을 쪽별 목록으로."""
    data = json.loads((FIXTURES / "operf_2026q1_layout.json").read_text(encoding="utf-8"))
    return [
        [LayoutBox(b["label"], b["score"], tuple(b["bbox"])) for b in page["boxes"]]
        for page in data["pages"]
    ]


@pytest.fixture
def operf_pdf() -> Path:
    if not OPERF_PDF.exists():
        pytest.skip(f"OPERF PDF 없음: {OPERF_PDF}")
    return OPERF_PDF
