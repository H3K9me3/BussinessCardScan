"""OCRエンジンの共通インターフェース。

新しいエンジンを追加する手順:
  1. OcrEngineBase を継承したクラスを meishi/ocr/<name>_ocr.py に作る
  2. name / display_name / available() / recognize() を実装する
  3. meishi/ocr/__init__.py の ENGINES に登録する
recognize() は「入力画像の座標系」で OcrLine のリストを返すこと。
"""
from __future__ import annotations

import unicodedata
import numpy as np

from ..models import OcrLine


class OcrEngineBase:
    name: str = "base"
    display_name: str = "base"

    def available(self) -> tuple[bool, str]:
        """(使用可能か, 使えない場合の理由)"""
        raise NotImplementedError

    def recognize(self, img_bgr: np.ndarray) -> list[OcrLine]:
        raise NotImplementedError


def _is_wide(ch: str) -> bool:
    return unicodedata.east_asian_width(ch) in ("W", "F")


def join_tokens(tokens: list[str], boxes: list[tuple] | None = None) -> str:
    """単語トークンを連結する。
    Windows OCR や Tesseract は日本語を1文字（数文字）ずつ区切って返すため、
    全角同士は原則つなげる。boxes（x,y,w,h）があれば、行内の通常の字間より
    明らかに広い隙間だけを空白にする（「山田　太郎」の姓名の区切りを残すため）。"""
    toks = [(t.strip(), boxes[i] if boxes else None) for i, t in enumerate(tokens)]
    toks = [x for x in toks if x[0]]
    gaps = []
    if boxes:
        for (ta, ba), (tb, bb) in zip(toks, toks[1:]):
            gaps.append(bb[0] - (ba[0] + ba[2]))
    pos_gaps = sorted(g for g in gaps if g > 0)
    median_gap = pos_gaps[len(pos_gaps) // 2] if pos_gaps else 0
    out = ""
    for i, (t, box) in enumerate(toks):
        if out:
            a, b = out[-1], t[0]
            if _is_wide(a) and _is_wide(b):
                if boxes:
                    gap = gaps[i - 1]
                    hgt = max(toks[i - 1][1][3], box[3], 1)
                    if gap > 0.5 * hgt and gap > 2.0 * max(median_gap, 1):
                        out += " "
            else:
                out += " "
        out += t
    return out


def union_bbox(boxes: list[tuple[float, float, float, float]]) -> tuple[int, int, int, int]:
    xs = [b[0] for b in boxes]
    ys = [b[1] for b in boxes]
    xe = [b[0] + b[2] for b in boxes]
    ye = [b[1] + b[3] for b in boxes]
    x, y = min(xs), min(ys)
    return int(x), int(y), int(max(xe) - x), int(max(ye) - y)
