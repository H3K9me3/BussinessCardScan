"""テスト用の「架空の名刺」を描画し、A4スキャン風の画像と辞書サンプルを作る。

実在の個人情報を使わずに、切り出し→OCR→補正の一連の動作を確認するためのもの。
  python tests/make_samples.py  →  tests/samples/ に出力
社名・氏名・メールはすべて架空（ドメインは予約済みの example.*）。
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import numpy as np
import cv2
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).parent / "samples"
DPI = 300
MM = DPI / 25.4
CARD_W, CARD_H = int(91 * MM), int(55 * MM)

FONT_CANDIDATES = [
    "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "C:/Windows/Fonts/meiryo.ttc", "C:/Windows/Fonts/YuGothM.ttc", "C:/Windows/Fonts/msgothic.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
]


def font(size: int, bold: bool = False):
    cands = FONT_CANDIDATES[::-1] if bold else FONT_CANDIDATES
    for f in cands:
        if Path(f).exists():
            try:
                return ImageFont.truetype(f, size, index=0)
            except Exception:
                continue
    return ImageFont.load_default()


CARDS = [
    dict(company="株式会社サンプル精機", dept="技術開発本部 電装設計部", title="課長",
         name="山田 太郎", kana="ヤマダ タロウ", en="Taro Yamada",
         zip="100-0005", addr="東京都千代田区丸の内1-2-3 サンプルビル 5F",
         tel="TEL 03-1234-5678", fax="FAX 03-1234-5679",
         email="taro.yamada@example.co.jp", url="www.example.co.jp"),
    dict(company="架空電子工業株式会社", dept="品質保証部 第二グループ", title="主任",
         name="佐藤 花子", kana="サトウ ハナコ", en="Hanako Sato",
         zip="220-0012", addr="神奈川県横浜市西区みなとみらい2-3-4",
         tel="T 045-222-3333", fax="", mobile="M 090-1111-2222",
         email="h-sato@example.com", url="https://www.example.com"),
    dict(company="テスト物流株式会社", dept="営業部", title="部長",
         name="鈴木 一郎", kana="スズキ イチロウ", en="Ichiro Suzuki",
         zip="460-0008", addr="愛知県名古屋市中区栄3-4-5",
         tel="TEL 052-333-4444", fax="FAX 052-333-4445",
         email="i.suzuki@example.net", url="www.example.net"),
    dict(company="ダミー化学株式会社", dept="研究開発センター", title="主任研究員",
         name="高橋 美咲", kana="タカハシ ミサキ", en="Misaki Takahashi",
         zip="530-0001", addr="大阪府大阪市北区梅田1-1-1",
         tel="TEL 06-6111-2222", fax="",
         email="misaki.takahashi@example.org", url="www.example.org"),
    dict(company="株式会社モック自動車", dept="電子制御開発部", title="エンジニア",
         name="伊藤 健", kana="イトウ ケン", en="Ken Ito",
         zip="252-0801", addr="神奈川県藤沢市長後1-2-3",
         tel="TEL 0466-12-3456", fax="FAX 0466-12-3457",
         email="ken.ito@example.co.jp", url="www.example.co.jp"),
    dict(company="合同会社プレースホルダー", dept="", title="代表社員",
         name="渡辺 翔", kana="ワタナベ ショウ", en="Sho Watanabe",
         zip="810-0001", addr="福岡県福岡市中央区天神2-2-2",
         tel="TEL 092-711-2233", fax="",
         email="sho@example.jp", url="www.example.jp"),
]


def draw_card(c: dict, layout: int = 0) -> np.ndarray:
    img = Image.new("RGB", (CARD_W, CARD_H), "white")
    d = ImageDraw.Draw(img)
    m = int(5 * MM)
    if layout == 0:
        d.text((m, m), c["company"], font=font(46, True), fill=(20, 40, 90))
        y = m + 70
        if c["dept"]:
            d.text((m, y), c["dept"], font=font(32), fill="black")
        d.text((m, y + 46), c["title"], font=font(32), fill="black")
        d.text((m, y + 95), c["kana"], font=font(24), fill=(80, 80, 80))
        d.text((m, y + 125), c["name"], font=font(80, True), fill="black")
        d.text((m + 520, y + 160), c["en"], font=font(28), fill=(60, 60, 60))
        y2 = CARD_H - m - 5 * 38
        d.text((m, y2), f"〒{c['zip']} {c['addr']}", font=font(28), fill="black")
        tel = c["tel"] + ("  " + c["fax"] if c.get("fax") else "")
        d.text((m, y2 + 40), tel, font=font(28), fill="black")
        if c.get("mobile"):
            d.text((m, y2 + 80), c["mobile"], font=font(28), fill="black")
        d.text((m, y2 + 120), "E-mail: " + c["email"], font=font(28), fill="black")
        d.text((m, y2 + 160), c["url"], font=font(28), fill="black")
    else:  # 右寄せレイアウト
        d.rectangle([0, 0, 24, CARD_H], fill=(0, 110, 80))
        d.text((m + 30, m), c["company"], font=font(44, True), fill="black")
        if c["dept"]:
            d.text((m + 30, m + 80), c["dept"] + "  " + c["title"], font=font(30), fill="black")
        else:
            d.text((m + 30, m + 80), c["title"], font=font(30), fill="black")
        d.text((m + 30, m + 140), c["name"], font=font(84, True), fill="black")
        d.text((m + 30, m + 240), c["en"], font=font(28), fill=(60, 60, 60))
        y2 = CARD_H - m - 4 * 38
        d.text((m + 30, y2), f"〒{c['zip']}", font=font(28), fill="black")
        d.text((m + 30, y2 + 38), c["addr"], font=font(28), fill="black")
        d.text((m + 30, y2 + 76), c["tel"] + (" / " + c["mobile"] if c.get("mobile") else ""),
               font=font(28), fill="black")
        d.text((m + 30, y2 + 114), c["email"] + "   " + c["url"], font=font(28), fill="black")
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def place(sheet, card, cx, cy, angle):
    h, w = card.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(M[0, 0]), abs(M[0, 1])
    nw, nh = int(h * sin + w * cos), int(h * cos + w * sin)
    M[0, 2] += nw / 2 - w / 2
    M[1, 2] += nh / 2 - h / 2
    rot = cv2.warpAffine(card, M, (nw, nh), borderValue=(0, 0, 0))
    mask = cv2.warpAffine(np.full((h, w), 255, np.uint8), M, (nw, nh))
    x0, y0 = int(cx - nw / 2), int(cy - nh / 2)
    # 影
    sh = cv2.GaussianBlur(mask, (31, 31), 0)
    region = sheet[y0 + 6:y0 + 6 + nh, x0 + 6:x0 + 6 + nw].astype(np.int32)
    region -= (sh[..., None].astype(np.int32) * 40 // 255)
    sheet[y0 + 6:y0 + 6 + nh, x0 + 6:x0 + 6 + nw] = np.clip(region, 0, 255).astype(np.uint8)
    roi = sheet[y0:y0 + nh, x0:x0 + nw]
    roi[mask > 0] = rot[mask > 0]


def make_sheet(bg=(225, 225, 225), seed=0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    A4W, A4H = int(210 * MM), int(297 * MM)
    sheet = np.full((A4H, A4W, 3), bg, np.uint8)
    noise = rng.integers(-6, 6, sheet.shape, dtype=np.int16)
    sheet = np.clip(sheet.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    pos = [(A4W * 0.27, A4H * 0.14), (A4W * 0.73, A4H * 0.14),
           (A4W * 0.27, A4H * 0.40), (A4W * 0.73, A4H * 0.40),
           (A4W * 0.27, A4H * 0.66), (A4W * 0.73, A4H * 0.66)]
    angles = [1.5, -2.0, 180.5, 0.0, 90.0, -1.0]
    for i, (c, p) in enumerate(zip(CARDS, pos)):
        place(sheet, draw_card(c, i % 2), p[0], p[1], angles[i])
    return sheet


def make_sheet_a3(bg=(225, 225, 225), seed=0, landscape=False) -> np.ndarray:
    """A3に名刺を敷き詰めたスキャン（縦: 3列×6段=18枚 / 横: 4列×5段=20枚）。"""
    rng = np.random.default_rng(seed)
    W, H = (int(420 * MM), int(297 * MM)) if landscape else (int(297 * MM), int(420 * MM))
    cols, rows = (4, 4) if landscape else (3, 6)
    sheet = np.full((H, W, 3), bg, np.uint8)
    noise = rng.integers(-6, 6, sheet.shape, dtype=np.int16)
    sheet = np.clip(sheet.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    k = 0
    for r in range(rows):
        for c in range(cols):
            cx, cy = W * (c + 0.5) / cols, H * (r + 0.5) / rows
            ang = float(rng.uniform(-3, 3)) + (180 if k % 7 == 3 else 0)
            place(sheet, draw_card(CARDS[k % len(CARDS)], k % 2), cx, cy, ang)
            k += 1
    return sheet


def make_dicts():
    # 郵便番号辞書サンプル（KEN_ALL形式・テスト用の最小データ）
    ken = [
        ["13101", "100  ", "1000005", "ﾄｳｷｮｳﾄ", "ﾁﾖﾀﾞｸ", "ﾏﾙﾉｳﾁ", "東京都", "千代田区", "丸の内", "0", "0", "1", "0", "0", "0"],
        ["14103", "220  ", "2200012", "ｶﾅｶﾞﾜｹﾝ", "ﾖｺﾊﾏｼﾆｼｸ", "ﾐﾅﾄﾐﾗｲ", "神奈川県", "横浜市西区", "みなとみらい", "0", "0", "1", "0", "0", "0"],
        ["23106", "460  ", "4600008", "ｱｲﾁｹﾝ", "ﾅｺﾞﾔｼﾅｶｸ", "ｻｶｴ", "愛知県", "名古屋市中区", "栄", "0", "0", "1", "0", "0", "0"],
        ["27127", "530  ", "5300001", "ｵｵｻｶﾌ", "ｵｵｻｶｼｷﾀｸ", "ｳﾒﾀﾞ", "大阪府", "大阪市北区", "梅田", "0", "0", "1", "0", "0", "0"],
        ["14205", "252  ", "2520801", "ｶﾅｶﾞﾜｹﾝ", "ﾌｼﾞｻﾜｼ", "ﾁｮｳｺﾞ", "神奈川県", "藤沢市", "長後", "0", "0", "0", "0", "0", "0"],
        ["40133", "810  ", "8100001", "ﾌｸｵｶｹﾝ", "ﾌｸｵｶｼﾁｭｳｵｳｸ", "ﾃﾝｼﾞﾝ", "福岡県", "福岡市中央区", "天神", "0", "0", "1", "0", "0", "0"],
    ]
    with open(OUT / "KEN_ALL_sample.csv", "w", newline="", encoding="cp932") as f:
        csv.writer(f, quoting=csv.QUOTE_ALL).writerows(ken)
    # 法人番号辞書サンプル（国税庁CSV形式・架空の法人）
    corp = [
        ("株式会社サンプル精機", "東京都", "千代田区"), ("架空電子工業株式会社", "神奈川県", "横浜市西区"),
        ("テスト物流株式会社", "愛知県", "名古屋市中区"), ("ダミー化学株式会社", "大阪府", "大阪市北区"),
        ("株式会社モック自動車", "神奈川県", "藤沢市"), ("合同会社プレースホルダー", "福岡県", "福岡市中央区"),
        ("株式会社サンプル製機", "大阪府", "大阪市中央区"), ("架空電子株式会社", "東京都", "港区"),
    ]
    rows = []
    for i, (n, p, c) in enumerate(corp, start=1):
        row = [""] * 30
        row[0] = str(i)
        row[1] = f"{9000000000000 + i:013d}"
        row[2], row[3], row[4] = "01", "0", "2024-01-01"
        row[6], row[8], row[9], row[10] = n, "301", p, c
        row[23] = "1"
        rows.append(row)
    with open(OUT / "corp_sample.csv", "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)


def make_sheet_1bit_tiff(out_path: Path, dark_bg: bool = True, seed: int = 10) -> Path:
    """複合機スキャン相当の 1-bit モノクロ2値 A3 TIFF（300dpi, CCITT Group 4）を架空名刺6枚で生成する。
    任意角度（±5°/±45°/90°/180°）＋角の黒帯装飾（黒背景では角欠け、白背景では外枠なし）を再現。"""
    W, H = int(420 * MM), int(297 * MM)
    bg_val = 0 if dark_bg else 255
    sheet = np.full((H, W, 3), bg_val, np.uint8)
    if dark_bg:
        # 複合機スキャン端の不均一な白フチを再現
        sheet[:110, :] = 255
        sheet[-25:, :] = 255
        sheet[:, :30] = 255
        sheet[:, -100:] = 255

    specs = [
        (0, W * 0.20, H * 0.25, 3.0, True),
        (1, W * 0.48, H * 0.25, 78.0, True),
        (2, W * 0.78, H * 0.24, -5.0, False),
        (3, W * 0.22, H * 0.72, -45.0, True),
        (4, W * 0.54, H * 0.74, 90.0, False),
        (5, W * 0.82, H * 0.72, 180.0, False),
    ]
    for ci, cx, cy, ang, has_wedge in specs:
        card = draw_card(CARDS[ci], ci % 2)
        gray = cv2.cvtColor(card, cv2.COLOR_BGR2GRAY)
        bw = np.where(gray < 175, 0, 255).astype(np.uint8)
        if has_wedge:
            tri = np.array([[int(CARD_W * 0.80), CARD_H], [CARD_W, CARD_H],
                            [CARD_W, int(CARD_H * 0.16)]], np.int32)
            cv2.fillConvexPoly(bw, tri, 0)
        card_bw = cv2.cvtColor(bw, cv2.COLOR_GRAY2BGR)
        M = cv2.getRotationMatrix2D((CARD_W / 2, CARD_H / 2), ang, 1.0)
        cos, sin = abs(M[0, 0]), abs(M[0, 1])
        nw, nh = int(CARD_H * sin + CARD_W * cos), int(CARD_H * cos + CARD_W * sin)
        M[0, 2] += nw / 2 - CARD_W / 2
        M[1, 2] += nh / 2 - CARD_H / 2
        rot = cv2.warpAffine(card_bw, M, (nw, nh), flags=cv2.INTER_NEAREST,
                             borderValue=(bg_val, bg_val, bg_val))
        mask = cv2.warpAffine(np.full((CARD_H, CARD_W), 255, np.uint8), M, (nw, nh),
                              flags=cv2.INTER_NEAREST)
        x0, y0 = int(cx - nw / 2), int(cy - nh / 2)
        roi = sheet[y0:y0 + nh, x0:x0 + nw]
        roi[mask > 0] = rot[mask > 0]

    pil_1bit = Image.fromarray(sheet[:, :, 0]).convert("1")
    pil_1bit.save(str(out_path), compression="group4", dpi=(DPI, DPI))
    return out_path


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    sheet = make_sheet()
    ok, buf = cv2.imencode(".png", sheet)
    buf.tofile(str(OUT / "a4_scan_gray_bg.png"))
    dark = make_sheet(bg=(25, 25, 25), seed=1)
    ok, buf = cv2.imencode(".png", dark)
    buf.tofile(str(OUT / "a4_scan_dark_bg.png"))
    for name, sh in (("a3_scan_portrait.png", make_sheet_a3()),
                     ("a3_scan_landscape_dark.png", make_sheet_a3((25, 25, 25), 2, True))):
        ok, buf = cv2.imencode(".png", sh)
        buf.tofile(str(OUT / name))
    make_sheet_1bit_tiff(OUT / "a3_1bit_dark_bg.tif", dark_bg=True)
    make_sheet_1bit_tiff(OUT / "a3_1bit_white_bg.tif", dark_bg=False)
    for i, c in enumerate(CARDS[:2]):
        ok, buf = cv2.imencode(".png", draw_card(c, i))
        buf.tofile(str(OUT / f"single_card_{i + 1}.png"))
    make_dicts()
    print("written:", *sorted(p.name for p in OUT.iterdir()))
