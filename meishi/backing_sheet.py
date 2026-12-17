"""スキャン用の黒い裏当て台紙（PDF）を作る。

使い方: 原稿台に名刺を下向きに並べ、この台紙を印刷面（黒い面）を下にしてかぶせ、ふたを閉じてスキャン。
名刺の白と台紙の黒の差がはっきり出るので、名刺の枠の検出が安定する。
トナー節約のため真っ黒ではなく濃いグレー（85%）にしている（それでも検出には十分な差が出る）。
黒い色画用紙があれば、それを使ってもよい。
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SIZES_MM = {"A4": (210, 297), "A3": (297, 420)}


def make_backing_pdf(path: Path, paper: str = "A4", dpi: int = 100, darkness: float = 0.85) -> Path:
    w_mm, h_mm = SIZES_MM[paper]
    px = lambda mm: int(round(mm / 25.4 * dpi))
    W, H = px(w_mm), px(h_mm)
    v = int(round(255 * (1 - darkness)))
    img = Image.new("RGB", (W, H), (v, v, v))
    d = ImageDraw.Draw(img)
    # 余白に小さく使い方（スキャン時は名刺の外側に来るので検出には影響しない）
    font = None
    for f in ("/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc", "C:/Windows/Fonts/meiryo.ttc", "C:/Windows/Fonts/YuGothM.ttc",
              "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"):
        if Path(f).exists():
            font = ImageFont.truetype(f, max(10, px(3)))
            break
    note = f"名刺スキャナ 裏当て台紙（{paper}）  名刺を下向きに並べ、この面を下にしてかぶせてスキャン。名刺どうしは5mm以上あける"
    d.text((px(6), px(4)), note, fill=(v + 60, v + 60, v + 60), font=font)
    path = Path(path)
    img.save(path, "PDF", resolution=dpi)
    return path
