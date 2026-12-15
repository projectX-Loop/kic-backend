"""레이아웃 검출(PP-DocLayoutV3). paddleocr는 만들 때 가져온다."""
import importlib.metadata

import numpy as np

from extraction.records import LayoutBox

LAYOUT_MODEL = "PP-DocLayoutV3 / paddleocr " + importlib.metadata.version("paddleocr")
THRESHOLD = 0.3  # PaddleOCR-VL 파이프라인의 값. 이 값에서 표 위 제목 블록이 잡힌다(설계서 3절)


class LayoutDetector:
    def __init__(self) -> None:  # gpu
        from paddleocr import LayoutDetection
        self._model = LayoutDetection(model_name="PP-DocLayoutV3")

    def detect(self, image: np.ndarray) -> list[LayoutBox]:  # gpu
        """RGB 쪽 이미지 → 상자(200dpi 픽셀). 모델에는 BGR 배열을 넘긴다."""
        bgr = np.ascontiguousarray(image[:, :, ::-1])
        result = self._model.predict(bgr, threshold=THRESHOLD)[0]
        return [LayoutBox(b["label"], float(b["score"]), tuple(float(v) for v in b["coordinate"]))
                for b in result["boxes"]]
