"""RapidOCR エンジン（PaddleOCR の PP-OCRv6 モデルを ONNX Runtime で実行）。

- 日本語・英語・数字を1つのモデルで読める。行ごとの信頼度（0〜1）を返すので「要確認」の判定が正確になる。
- モデルは pip パッケージ（rapidocr）に同梱されており、外部通信なしで動く（ライセンス Apache-2.0）。
- CPUのみで動作（1枚あたり約1〜2秒）。GPU・追加ソフトは不要。
"""
from __future__ import annotations

import logging

import numpy as np

from .base import OcrEngineBase, union_bbox
from ..models import OcrLine


class RapidOcrEngine(OcrEngineBase):
    name = "rapidocr"
    display_name = "RapidOCR（PP-OCR・高精度・推奨）"

    def __init__(self):
        self._eng = None

    def available(self) -> tuple[bool, str]:
        try:
            import rapidocr  # noqa: F401
            import onnxruntime  # noqa: F401
        except ImportError as e:
            return False, f"未インストールです（{e.name}）。ライブラリ一式を入れてください"
        try:
            self._get()
            return True, ""
        except Exception as e:
            return False, f"起動できません: {type(e).__name__}: {e}"

    def _get(self):
        if self._eng is None:
            for n in ("RapidOCR", "rapidocr"):
                logging.getLogger(n).setLevel(logging.WARNING)
            from rapidocr import RapidOCR
            # 同梱モデル（PP-OCRv6 small）を使う。外部からモデルをダウンロードする設定にはしない
            self._eng = RapidOCR(params={"Global.log_level": "warning"}) if self._accepts_log() else RapidOCR()
        return self._eng

    @staticmethod
    def _accepts_log() -> bool:
        try:
            import rapidocr, os, yaml
            c = yaml.safe_load(open(os.path.join(os.path.dirname(rapidocr.__file__), "config.yaml"), encoding="utf-8"))
            return "log_level" in (c.get("Global") or {})
        except Exception:
            return False

    def recognize(self, img_bgr: np.ndarray, use_cls: bool | None = None) -> list[OcrLine]:
        eng = self._get()
        if use_cls is None:
            r = eng(img_bgr, use_det=True, use_cls=True)
        else:
            r = eng(img_bgr, use_det=True, use_cls=use_cls)
        if r is None or getattr(r, "txts", None) is None or getattr(r, "boxes", None) is None:
            return []
        lines = []
        for box, txt, sc in zip(r.boxes, r.txts, r.scores):
            p = np.asarray(box, dtype=float)
            x, y = p[:, 0].min(), p[:, 1].min()
            lines.append(OcrLine(str(txt), union_bbox([(x, y, p[:, 0].max() - x, p[:, 1].max() - y)]),
                                 float(sc), self.name))
        lines.sort(key=lambda l: (l.bbox[1], l.bbox[0]))
        return lines

    def recognize_crop(self, img_bgr: np.ndarray) -> tuple[str, float] | None:
        """切り出し済み1行画像に対して検出を飛ばし認識モデルのみを実行する（細い「一」等の補完用）。"""
        eng = self._get()
        try:
            r = eng(img_bgr, use_det=False, use_cls=False)
        except Exception:
            return None
        finally:
            if hasattr(eng, "use_det"):
                eng.use_det = True
        if r is None or not getattr(r, "txts", None):
            return None
        txts = list(r.txts)
        scores = list(r.scores) if getattr(r, "scores", None) is not None else [0.85] * len(txts)
        txt = "".join(str(t) for t in txts).strip()
        sc = float(min(scores)) if scores else 0.0
        return (txt, sc) if txt else None

