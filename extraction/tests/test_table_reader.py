import pytest

from extraction.records import InputError
from extraction.table_reader import ascii_model_dir


def test_ascii_dir_is_returned_as_is(tmp_path):
    assert ascii_model_dir(tmp_path) == tmp_path
def test_non_ascii_dir_gets_a_junction(tmp_path):
    real = tmp_path / "모델" / "PaddleOCR-VL-1.6"; real.mkdir(parents=True); (real / "config.json").write_text("{}")
    link = ascii_model_dir(real, link_root=tmp_path / "links")
    assert str(link).isascii() and (link / "config.json").exists()
    assert ascii_model_dir(real, link_root=tmp_path / "links") == link         # 두 번째는 재사용
def test_missing_model_dir(tmp_path):
    with pytest.raises(InputError): ascii_model_dir(tmp_path / "없음")


def test_reader_asks_paddleocr_for_the_chosen_vl_version(tmp_path, monkeypatch):
    import sys
    import types
    from importlib.metadata import version
    from extraction.table_reader import TableReader
    asked = {}
    fake = types.ModuleType("paddleocr")
    fake.PaddleOCRVL = lambda **kw: asked.update(kw)
    monkeypatch.setitem(sys.modules, "paddleocr", fake)
    assert TableReader(tmp_path).model_name == f"PaddleOCR-VL-1.8 / paddleocr {version('paddleocr')}"
    assert (asked["pipeline_version"], asked["vl_rec_model_dir"]) == ("v1.8", str(tmp_path))
    assert TableReader(tmp_path, "1.6").model_name.startswith("PaddleOCR-VL-1.6 /") and asked["pipeline_version"] == "v1.6"


def fake_reader(tmp_path, monkeypatch, blocks):
    """모델 없이 TableReader를 만든다. (reader, predict가 받은 인자 목록)."""
    import sys
    import types
    from extraction.table_reader import TableReader
    calls = []

    class Model:
        def __init__(self, **kw): pass
        def predict(self, image, **kw):
            calls.append({"image": image, **kw})
            return [{"parsing_res_list": blocks}]

    fake = types.ModuleType("paddleocr")
    fake.PaddleOCRVL = Model
    monkeypatch.setitem(sys.modules, "paddleocr", fake)
    return TableReader(tmp_path), calls


def test_read_text_uses_the_ocr_prompt_and_joins_blocks(tmp_path, monkeypatch):
    import numpy as np
    reader, calls = fake_reader(tmp_path, monkeypatch, [{"block_label": "ocr", "block_content": "1,234"},
                                                        {"block_label": "ocr", "block_content": "(5)"}])
    rgb = np.arange(24, dtype=np.uint8).reshape(2, 4, 3)
    assert reader.read_text(rgb) == "1,234 (5)"
    assert calls[-1]["prompt_label"] == "ocr" and calls[-1]["use_layout_detection"] is False
    assert (calls[-1]["image"] == rgb[:, :, ::-1]).all()            # 모델에는 BGR


def test_read_text_with_no_blocks_is_empty(tmp_path, monkeypatch):
    import numpy as np
    reader, _ = fake_reader(tmp_path, monkeypatch, [])
    assert reader.read_text(np.zeros((2, 2, 3), np.uint8)) == ""
