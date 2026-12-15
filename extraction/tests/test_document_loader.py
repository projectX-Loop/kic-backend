import numpy as np
import pymupdf
import pytest

from conftest import make_pdf
from extraction.document_loader import file_sha256, line_table_bboxes, open_pdf, page_words, render_page
from extraction.records import InputError


def test_missing_file(tmp_path):
    with pytest.raises(InputError, match="없"): open_pdf(tmp_path / "none.pdf")
def test_not_a_pdf(tmp_path):
    p = tmp_path / "a.pdf"; p.write_text("hello")
    with pytest.raises(InputError, match="PDF"): open_pdf(p)
def test_encrypted(tmp_path):
    p = tmp_path / "e.pdf"; doc = pymupdf.open(); doc.new_page()
    doc.save(p, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
    with pytest.raises(InputError, match="암호"): open_pdf(p)
def test_sha256(tmp_path):
    p = tmp_path / "a.bin"; p.write_bytes(b"abc")
    assert file_sha256(p) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
def test_blank_page_has_no_words_and_no_tables(tmp_path):
    with open_pdf(make_pdf(tmp_path / "b.pdf", [[]])) as doc:
        assert page_words(doc[0]) == [] and line_table_bboxes(doc[0]) == []
def test_render_size(tmp_path):
    with open_pdf(make_pdf(tmp_path / "b.pdf", [[]])) as doc:   # 기본 쪽 595×842pt
        img = render_page(doc[0])
    h, width, channels = img.shape
    assert abs(h - 2339) <= 1 and abs(width - 1653) <= 1 and channels == 3 and img.dtype == np.uint8

# 실제 PDF
def test_operf_page1_words(operf_pdf):
    with open_pdf(operf_pdf) as doc: words = page_words(doc[0])
    texts = [x.text for x in words]
    assert texts.count("*") == 12
    assert "IRR1" not in texts and "IRR" in texts
    sups = [x for x in words if x.superscript]
    assert [x.text for x in sups] == ["1", "1"] and all(x.size < 6 for x in sups)
    assert all(x.bbox[0] == pytest.approx(35.6, abs=0.1) for x in words if x.text == "*")
def test_operf_page9_footnote_one_is_small_not_superscript(operf_pdf):
    with open_pdf(operf_pdf) as doc: words = page_words(doc[8])
    one = next(x for x in words if x.text == "1" and x.bbox[1] > 480)
    assert not one.superscript and one.size == pytest.approx(4.2, abs=0.1)
def test_operf_line_tables(operf_pdf):
    with open_pdf(operf_pdf) as doc:
        assert line_table_bboxes(doc[0]) == [pytest.approx((35.6, 103.0, 551.7, 730.8), abs=0.1)]
