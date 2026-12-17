"""PaddleOCR エンジン（任意・高精度）。

- pip install paddleocr paddlepaddle で導入（サイズ大）。
- 初回起動時にモデルをインターネットから取得しようとするため、社内のオフラインPCでは
  事前に別PCでモデルを取得してフォルダごとコピーし、環境変数 MEISHI_PADDLE_MODEL_DIR か
  設定の extra["paddle_model_dir"] で指定する運用にする（docs/HANDOFF_FOR_CHATGPT.md 参照）。
- PaddleOCR 2.x（.ocr）と 3.x（.predict）の両方の戻り値形式に対応。
"""
from __future__ import annotations

import numpy as np

from .base import OcrEngineBase, union_bbox
from ..models import OcrLine


class PaddleOcrEngine(OcrEngineBase):
    name = "paddle"
    display_name = "PaddleOCR（任意・要モデル配置）"

    def __init__(self, lang: str = "japan"):
        self.lang = lang
        self._ocr = None

    def available(self) -> tuple[bool, str]:
        try:
            import paddleocr  # noqa: F401
            return True, ""
        except ImportError:
            return False, "paddleocr が未インストールです"

    def _get(self):
        if self._ocr is None:
            from paddleocr import PaddleOCR
            try:
                self._ocr = PaddleOCR(lang=self.lang, use_textline_orientation=True)
            except TypeError:  # 2.x
                self._ocr = PaddleOCR(lang=self.lang, use_angle_cls=True, show_log=False)
        return self._ocr

    def recognize(self, img_bgr: np.ndarray) -> list[OcrLine]:
        ocr = self._get()
        lines: list[OcrLine] = []
        if hasattr(ocr, "predict"):
            for res in ocr.predict(img_bgr):
                r = res.json.get("res", res) if hasattr(res, "json") else res
                for text, score, poly in zip(r["rec_texts"], r["rec_scores"], r["rec_polys"]):
                    p = np.asarray(poly)
                    x, y = p[:, 0].min(), p[:, 1].min()
                    lines.append(OcrLine(text, union_bbox([(x, y, p[:, 0].max() - x, p[:, 1].max() - y)]),
                                         float(score), self.name))
        else:
            for page in ocr.ocr(img_bgr, cls=True) or []:
                for box, (text, score) in page or []:
                    p = np.asarray(box)
                    x, y = p[:, 0].min(), p[:, 1].min()
                    lines.append(OcrLine(text, union_bbox([(x, y, p[:, 0].max() - x, p[:, 1].max() - y)]),
                                         float(score), self.name))
        lines.sort(key=lambda l: (l.bbox[1], l.bbox[0]))
        return lines
