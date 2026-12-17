"""診断用画像の書き出し（枠の検出がうまくいかない原因を、個人情報なしで共有するため）。

スキャン画像から「文字」だけを消し（名刺の縁・背景・影・模様の大きな形は残す）、
検出した枠を重ねて保存する。送る前に、読める文字が残っていないか必ず目で確認してもらう。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import cv2

from .imaging import imwrite


def erase_text(img: np.ndarray, long_side: int = 2000) -> np.ndarray:
    """文字（周囲より暗い、または明るい小さな形）を周囲の色で塗りつぶす。名刺の縁のような長い形は残す。"""
    H, W = img.shape[:2]
    sc = min(1.0, long_side / max(H, W))
    small = cv2.resize(img, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA) if sc < 1 else img.copy()
    h, w = small.shape[:2]
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    max_glyph = int(max(h, w) * 0.05)          # これより小さい形＝文字（ページ長辺の5%）
    mask = np.zeros((h, w), np.uint8)
    for inv in (cv2.THRESH_BINARY_INV, cv2.THRESH_BINARY):   # 暗い文字・白抜き文字の両方
        m = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, inv, 25, 12)
        n, lab, st, _ = cv2.connectedComponentsWithStats(m)
        small_ids = np.where((np.maximum(st[:, 2], st[:, 3]) < max_glyph) & (np.arange(n) > 0))[0]
        mask |= np.isin(lab, small_ids).astype(np.uint8) * 255
    mask = cv2.dilate(mask, np.ones((5, 5), np.uint8))
    # 文字を消した下地: 大きく平滑化した画像で置き換える
    bg = cv2.medianBlur(small, 31)
    out = small.copy()
    out[mask > 0] = bg[mask > 0]
    # 念のため名刺の内側をさらに粗くする（残った細部を判読不能に）
    k = max(3, int(max(h, w) * 0.004)) | 1
    out = cv2.GaussianBlur(out, (k, k), 0)
    return out


def export_diagnostic(page: np.ndarray, quads: list[np.ndarray], out_dir: Path, name: str,
                      info: dict | None = None) -> Path:
    """文字を消した画像に、検出した枠と番号を重ねて保存する。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    H, W = page.shape[:2]
    red = erase_text(page)
    sc = red.shape[1] / W
    for i, q in enumerate(quads, start=1):
        pts = (np.asarray(q) * sc).astype(np.int32)
        cv2.polylines(red, [pts], True, (0, 0, 230), max(2, red.shape[1] // 400))
        c = pts.mean(axis=0).astype(int)
        cv2.putText(red, str(i), (int(c[0]) - 10, int(c[1]) + 10), cv2.FONT_HERSHEY_SIMPLEX,
                    red.shape[1] / 900, (0, 0, 230), max(2, red.shape[1] // 500))
    p = out_dir / f"診断_{name}.png"
    imwrite(p, red)
    meta = {"元画像サイズ": [W, H], "検出した枠の数": len(quads), **(info or {})}
    (out_dir / f"診断_{name}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return p
