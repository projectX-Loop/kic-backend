"""PDF 열기·해시·쪽 이미지·원문 단어·선 기준 표 영역."""
import hashlib
import logging
from pathlib import Path

import numpy as np
import pymupdf

from extraction.records import Bbox, InputError, Word, union

log = logging.getLogger(__name__)


def open_pdf(path: Path) -> pymupdf.Document:
    path = Path(path)
    if not path.is_file():
        raise InputError(f"파일이 없다: {path}")
    try:
        doc = pymupdf.open(path)
    except Exception as e:
        raise InputError(f"PDF로 열 수 없다: {path} ({e})") from e
    if not doc.is_pdf:
        doc.close()
        raise InputError(f"PDF가 아니다: {path}")
    if doc.needs_pass:  # 암호 PDF는 열기는 되고 needs_pass가 참이 된다
        doc.close()
        raise InputError(f"암호가 걸린 PDF다: {path}")
    return doc


def file_sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def render_page(page: pymupdf.Page, dpi: int = 200) -> np.ndarray:
    """H×W×3 uint8 RGB."""
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3).copy()


def page_words(page: pymupdf.Page) -> list[Word]:
    """rawdict 글자로 단어를 만든다. 공백, 그리고 위첨자 비트·글자 크기가 바뀌는 span 경계에서 끊는다."""
    words: list[Word] = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            chars: list = []  # 지금 단어의 글자 사각형
            text, key = "", None  # key = (위첨자, 크기)

            def flush():
                nonlocal chars, text
                if chars:
                    words.append(Word(text, union(chars), key[0], key[1]))
                chars, text = [], ""

            for span in line["spans"]:
                span_key = (bool(span["flags"] & 1), span["size"])
                if span_key != key:
                    flush()
                    key = span_key
                for ch in span["chars"]:
                    if ch["c"].isspace():
                        flush()
                    else:
                        chars.append(tuple(ch["bbox"]))
                        text += ch["c"]
            flush()
    return words


def line_table_bboxes(page: pymupdf.Page) -> list[Bbox]:
    try:
        return [tuple(t.bbox) for t in page.find_tables(strategy="lines").tables]
    except Exception:
        log.exception("선 기준 표 찾기 실패: %d쪽", page.number + 1)
        return []
