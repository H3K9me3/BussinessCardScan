"""Tesseract OCR エンジン（オフライン）。

- Windows版は UB Mannheim のインストーラ等で導入し、jpn / jpn_vert / eng の学習データを入れる。
- 設定画面で tesseract.exe のパスを指定できる（PATHに無い場合）。
- 単語ごとの信頼度を返すので、行の信頼度は単語の平均とする。
"""
from __future__ import annotations

import shutil
import numpy as np
import cv2

from .base import OcrEngineBase, join_tokens, union_bbox
from ..models import OcrLine


class TesseractOcrEngine(OcrEngineBase):
    name = "tesseract"
    display_name = "Tesseract OCR（要インストール）"

    def __init__(self, cmd: str = "", lang: str = "jpn+eng", psm: int = 11):
        self.cmd = cmd
        self.lang = lang
        self.psm = psm

    def _pt(self):
        import pytesseract
        if self.cmd:
            pytesseract.pytesseract.tesseract_cmd = self.cmd
        return pytesseract

    def available(self) -> tuple[bool, str]:
        try:
            pt = self._pt()
        except ImportError:
            return False, "pytesseract が未インストールです"
        if not self.cmd and not shutil.which("tesseract"):
            return False, "tesseract.exe が見つかりません（設定でパスを指定してください）"
        try:
            langs = pt.get_languages(config="")
        except Exception as e:
            return False, f"Tesseract を起動できません: {e}"
        missing = [l for l in self.lang.split("+") if l not in langs]
        if missing:
            return False, f"学習データが不足: {', '.join(missing)}"
        return True, ""

    def recognize(self, img_bgr: np.ndarray) -> list[OcrLine]:
        pt = self._pt()
        rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
        data = pt.image_to_data(rgb, lang=self.lang, config=f"--psm {self.psm}",
                                output_type=pt.Output.DICT)
        groups: dict[tuple, list[int]] = {}
        for i, txt in enumerate(data["text"]):
            if not str(txt).strip():
                continue
            key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
            groups.setdefault(key, []).append(i)
        lines: list[OcrLine] = []
        for idxs in groups.values():
            idxs.sort(key=lambda i: data["left"][i])
            boxes = [(data["left"][i], data["top"][i], data["width"][i], data["height"][i]) for i in idxs]
            text = join_tokens([str(data["text"][i]) for i in idxs], boxes)
            confs = [float(data["conf"][i]) for i in idxs if float(data["conf"][i]) >= 0]
            # 文字数で重み付け平均
            wts = [len(str(data["text"][i]).strip()) for i in idxs if float(data["conf"][i]) >= 0]
            conf = (sum(c * w for c, w in zip(confs, wts)) / sum(wts) / 100.0) if wts and sum(wts) else None
            lines.append(OcrLine(text=text, bbox=union_bbox(boxes), confidence=conf,
                                 engine=self.name))
        lines.sort(key=lambda l: (l.bbox[1], l.bbox[0]))
        return lines
