"""표 이미지 → 표 HTML. PaddleOCR-VL 1.8·1.6(로컬). paddleocr는 만들 때 가져온다."""
import importlib.metadata
import os
import subprocess
from pathlib import Path

import numpy as np

from extraction.records import InputError

_PADDLEOCR = "paddleocr " + importlib.metadata.version("paddleocr")
OCR_MODEL = f"PaddleOCR-VL-1.8 / {_PADDLEOCR}"


def ascii_model_dir(model_dir: Path, link_root: Path | None = None) -> Path:
    """경로가 ASCII면 그대로, 아니면 <link_root>\\<폴더 이름> 폴더 연결(junction)을 만들거나 재사용."""
    model_dir = Path(model_dir)
    if not model_dir.is_dir():
        raise InputError(f"모델 폴더가 없다: {model_dir}")
    if str(model_dir).isascii():
        return model_dir
    root = Path(link_root) if link_root else Path(os.environ["LOCALAPPDATA"]) / "kic-backend"
    link = root / model_dir.name
    if link.exists():
        if not os.path.samefile(link, model_dir):
            raise InputError(f"{link}가 이미 다른 폴더를 가리킨다")
        return link
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(model_dir.resolve())],
                   check=True, capture_output=True)
    return link


def _field(block, name: str):
    """블록은 dict(block_label/block_content) 또는 .label·.content 객체."""
    if isinstance(block, dict):
        return block.get(f"block_{name}", block.get(name))
    return getattr(block, name)


class TableReader:
    def __init__(self, model_dir: Path, version: str = "1.8") -> None:  # gpu
        """version은 model_dir에 든 모델의 판("1.8" | "1.6"). 1.8은 paddleocr 3.8.0부터 돈다."""
        from paddleocr import PaddleOCRVL
        self.model_name = f"PaddleOCR-VL-{version} / {_PADDLEOCR}"
        self._model = PaddleOCRVL(pipeline_version=f"v{version}", vl_rec_model_dir=str(ascii_model_dir(model_dir)),
                                  use_doc_orientation_classify=False, use_doc_unwarping=False)

    def _blocks(self, image: np.ndarray, prompt: str) -> list:  # gpu
        """RGB 이미지를 읽은 블록들. 모델에는 BGR 배열을 넘긴다."""
        bgr = np.ascontiguousarray(image[:, :, ::-1])
        return self._model.predict(bgr, use_layout_detection=False, prompt_label=prompt)[0]["parsing_res_list"]

    def read(self, image: np.ndarray) -> str:  # gpu
        """RGB 표 이미지 → 표 HTML. table 블록이 없으면 ValueError."""
        for block in self._blocks(image, "table"):
            if _field(block, "label") == "table":
                return _field(block, "content")
        raise ValueError("OCR 결과에 table 블록이 없다")

    def read_text(self, image: np.ndarray) -> str:  # gpu
        """RGB 칸 이미지 → 글자. 블록이 여럿이면 공백으로 잇고, 없으면 빈 문자열."""
        return " ".join(_field(b, "content") for b in self._blocks(image, "ocr"))
