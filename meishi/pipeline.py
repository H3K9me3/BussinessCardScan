"""名刺1枚分の処理パイプライン（UIから独立。コマンドラインやテストからも使える）。

  切り出し済み名刺画像
    → 向き判定（0/90/180/270度でOCRして最も「名刺らしい」結果を採用）
    → OCR（主エンジン、任意で副エンジン）
    → 項目振り分け（parse.py）
    → 補正・検証（validate.py）
    → 2エンジンの結果を突き合わせ（副エンジン設定時）
    → 画像保存・重複チェック・DB登録
"""
from __future__ import annotations

import datetime as dt
import logging
import sys
import uuid
from pathlib import Path
from typing import Optional

import numpy as np

from .config import AppConfig
from .db import Database
from .detect import detect_cards, looks_like_single_card, whole_image_quad
from .dictionaries import PostalDict, CorpDict
from .imaging import (warp_quad, rotate90, prepare_for_ocr, imwrite,
                      is_binary_derived, mask_solid_black_regions)
from .models import (CardRecord, FieldValue, OcrLine, FIELD_KEYS, STATUS_RANK,
                     STATUS_OK, STATUS_VERIFIED, STATUS_WARNING, STATUS_CORRECTED)
from .ocr import create_engine
from .parse import parse_lines, EMAIL_RE, PHONE_RE, ZIP_RE, LEGAL_RE
from .textnorm import is_cjk, nfkc
from .validate import Validator

log = logging.getLogger(__name__)


def trim_border(card: np.ndarray, ratio: float = 0.008) -> np.ndarray:
    """切り出した名刺の縁（影・背景の映り込み）を少し削る。縁の線がOCRで文字化けするのを防ぐ。"""
    h, w = card.shape[:2]
    dy, dx = max(1, int(h * ratio)), max(1, int(w * ratio))
    return card[dy:h - dy, dx:w - dx]


def find_unread_regions(img: np.ndarray, lines: list[OcrLine], max_regions: int = 8) -> list[tuple[int, int, int, int]]:
    """文字（インク）があるのにOCR結果が重なっていない領域を探す。
    Windows OCR は小さい字や孤立した短い語（「部長」など）を丸ごと読み飛ばすことがあるため。"""
    import cv2
    H, W = img.shape[:2]
    binary_like = is_binary_derived(img)
    src = mask_solid_black_regions(img) if binary_like else img
    gray = cv2.cvtColor(src, cv2.COLOR_BGR2GRAY)
    if binary_like:
        # すでに2値由来の画像では重複した適応的二値化を避け、単純しきい値でインクを抽出
        th = (gray < 180).astype(np.uint8) * 255
    else:
        th = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 15)
    kx = max(9, W // 60)
    blobs = cv2.dilate(th, cv2.getStructuringElement(cv2.MORPH_RECT, (kx, 3)))
    n, _, stats, _ = cv2.connectedComponentsWithStats(blobs)
    covered = np.zeros((H, W), np.uint8)
    for l in lines:
        x, y, w, h = l.bbox
        covered[max(0, y - 3):y + h + 3, max(0, x - 3):x + w + 3] = 1
    out = []
    edge = int(min(H, W) * 0.02)
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if not (H * 0.018 <= h <= H * 0.25) or w < h * 0.8 or w > W * 0.95:
            continue
        if x <= edge or y <= edge or x + w >= W - edge or y + h >= H - edge:
            continue   # 名刺の縁の影など
        ink = int(th[y:y + h, x:x + w].sum() // 255)
        if ink < w * h * 0.06:
            continue
        cov = covered[y:y + h, x:x + w].mean()
        if cov < 0.35:
            out.append((int(x), int(y), int(w), int(h)))
    out.sort(key=lambda b: -b[2] * b[3])
    return out[:max_regions]


def _horiz_line_ratio(lines: list[OcrLine]) -> float:
    """2文字以上の行のうち、横長（w >= h * 0.9）のbboxを持つ行の割合を返す。"""
    multi = [l for l in lines if len(nfkc(l.text).strip()) >= 2 and l.bbox[2] > 0 and l.bbox[3] > 0]
    if not multi:
        return 0.0
    horiz = sum(1 for l in multi if l.bbox[2] >= l.bbox[3] * 0.9)
    return horiz / len(multi)


def _orientation_score(lines: list[OcrLine]) -> float:
    from .ocrscore import card_orientation_score
    return card_orientation_score(lines)


def _scale_lines(lines: list[OcrLine], scale: float) -> list[OcrLine]:
    if scale == 1.0:
        return lines
    for l in lines:
        x, y, w, h = l.bbox
        l.bbox = (int(x / scale), int(y / scale), int(w / scale), int(h / scale))
    return lines


def _same(a: str, b: str) -> bool:
    return nfkc(a).replace(" ", "").lower() == nfkc(b).replace(" ", "").lower()


def merge_engine_results(a: dict[str, FieldValue], b: dict[str, FieldValue]) -> None:
    """主エンジン a の結果に副エンジン b の結果を突き合わせる（a をその場で更新）。"""
    for k in FIELD_KEYS:
        fa, fb = a[k], b[k]
        if not fb.value:
            continue
        if not fa.value:
            a[k] = fb
            fb.status = STATUS_WARNING if fb.status != STATUS_VERIFIED else fb.status
            fb.messages.append("副エンジンのみが読み取った値")
            continue
        if _same(fa.value, fb.value):
            fa.confidence = min(1.0, fa.confidence + 0.1)
            if fa.status in (STATUS_OK, STATUS_CORRECTED):
                fa.status = STATUS_VERIFIED
            fa.messages.append("2つのOCRエンジンで一致")
            continue
        ra, rb = STATUS_RANK.get(fa.status, 0), STATUS_RANK.get(fb.status, 0)
        if rb > ra:
            fb.add_candidate(fa.value)
            for c in fa.candidates:
                fb.add_candidate(c)
            fb.messages.append(f"副エンジンの値を採用（主エンジン: {fa.value}）")
            a[k] = fb
        else:
            fa.add_candidate(fb.value)
            if ra == rb and fa.status != STATUS_VERIFIED:
                fa.status = STATUS_WARNING
                fa.confidence = min(fa.confidence, 0.5)
                fa.messages.append(f"OCRエンジン間で不一致（副エンジン: {fb.value}）")


class Pipeline:
    def __init__(self, cfg: AppConfig, db: Database):
        self.cfg = cfg
        self.db = db
        self.primary = create_engine(cfg.ocr_engine, cfg)
        if self.primary is not None and cfg.ocr_engine == "rapidocr" and not self.primary.available()[0]:
            log.warning("rapidocr unavailable; falling back to windows")
            self.primary = create_engine("windows" if sys.platform == "win32" else "tesseract", cfg)
        self.secondary = create_engine(cfg.ocr_secondary_engine, cfg) \
            if cfg.ocr_secondary_engine not in ("", "none", cfg.ocr_engine) else None
        self.postal = PostalDict(cfg.postal_db_path())
        self.corp = CorpDict(cfg.corp_db_path())
        self.last_image: Optional[np.ndarray] = None
        self.refresh_learned()

    def refresh_learned(self):
        self.validator = Validator(self.cfg, self.postal, self.corp, self.db.learned())

    def check(self) -> list[str]:
        """使用前チェック。問題があればメッセージのリストを返す。"""
        msgs = []
        if self.primary is None:
            msgs.append("OCRエンジンが選択されていません")
        else:
            ok, why = self.primary.available()
            if not ok:
                msgs.append(f"主OCRエンジン（{self.primary.display_name}）が使えません: {why}")
        if self.secondary:
            ok, why = self.secondary.available()
            if not ok:
                msgs.append(f"副OCRエンジン（{self.secondary.display_name}）が使えません: {why}")
        return msgs

    # ---------- 切り出し ----------
    def detect(self, page: np.ndarray, single_card_hint: bool = False,
               dpi: Optional[float | tuple[float, float]] = None) -> list[np.ndarray]:
        if single_card_hint or looks_like_single_card(page):
            quads = detect_cards(page, 0.3, 1.0, dpi=dpi)
            return quads[:1] or [whole_image_quad(page)]
        return detect_cards(page, self.cfg.card_min_area_ratio, self.cfg.card_max_area_ratio, dpi=dpi)

    # ---------- OCR ----------
    def _ocr(self, engine, img: np.ndarray, orient_check: bool = False) -> list[OcrLine]:
        prep, scale = prepare_for_ocr(img, self.cfg.ocr_target_width, self.cfg.enhance_contrast)
        if orient_check and getattr(engine, "name", "") == "rapidocr":
            # 向き判定時は RapidOCR 内部の 180° 自動反転を無効化し、0° と 180° を明確に識別する
            lines = engine.recognize(prep, use_cls=False)
        else:
            lines = engine.recognize(prep)
        return _scale_lines(lines, scale)

    def orient_and_ocr(self, card: np.ndarray) -> tuple[np.ndarray, list[OcrLine], int]:
        mode = self.cfg.orientation_mode
        if mode == "none":
            angles = [0]
        elif mode == "auto2":
            angles = [0, 180]
        else:
            # 縦長切り出し（90°/270°配置された横型名刺）は先に横向き候補（90°/270°）を試す
            angles = [90, 270, 0, 180] if card.shape[0] > card.shape[1] else [0, 180, 90, 270]
        orient_check = len(angles) > 1
        best = None
        for idx, ang in enumerate(angles):
            img = rotate90(card, ang)
            lines = self._ocr(self.primary, img, orient_check=orient_check)
            sc = _orientation_score(lines)
            hr = _horiz_line_ratio(lines)
            log.debug("angle=%s score=%.1f horiz=%.2f", ang, sc, hr)
            if best is None or sc > best[0]:
                best = (sc, img, lines, ang)
            # 横書きとして十分に名刺らしい正立結果が得られたら残りの角度は省略（高速化）
            if idx < 2 and sc > 150 and hr >= 0.70:
                break
        return best[1], best[2], best[3]

    def _reocr_unread(self, img: np.ndarray, lines: list[OcrLine]) -> list[OcrLine]:
        """読み飛ばされた領域だけを切り出し、拡大して読み直す。"""
        import cv2
        from .parse import is_noise
        added = []
        for (x, y, w, h) in find_unread_regions(img, lines):
            pad = max(6, int(h * 0.4))
            x0, y0 = max(0, x - pad), max(0, y - pad)
            x1, y1 = min(img.shape[1], x + w + pad), min(img.shape[0], y + h + pad)
            crop = img[y0:y1, x0:x1]
            sc = float(np.clip(64 / max(h, 1), 1.5, 4.0))
            big = cv2.resize(crop, None, fx=sc, fy=sc, interpolation=cv2.INTER_CUBIC)
            big = cv2.copyMakeBorder(big, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=(255, 255, 255))
            try:
                got = self.primary.recognize(big)
            except Exception as e:
                log.debug("reocr failed: %s", e)
                continue
            for l in got:
                if is_noise(l.text, l.confidence):
                    continue
                bx, by, bw, bh = l.bbox
                l.bbox = (int(x0 + (bx - 40) / sc), int(y0 + (by - 40) / sc), int(bw / sc), int(bh / sc))
                l.engine = (l.engine or "") + "+reocr"
                added.append(l)
        if not added:
            return lines
        # 読み直した領域に重なっていた雑音行（「ロ」など）は捨てる
        def inside(a, b):
            ax, ay, aw, ah = a
            bx, by, bw, bh = b
            return ax >= bx - 4 and ay >= by - 4 and ax + aw <= bx + bw + 4 and ay + ah <= by + bh + 4
        keep = [l for l in lines if not (is_noise(l.text, l.confidence) and any(inside(l.bbox, a.bbox) for a in added))]
        return sorted(keep + added, key=lambda l: (l.bbox[1], l.bbox[0]))

    def _recover_trailing_kanji(self, img: np.ndarray, lines: list[OcrLine]) -> list[OcrLine]:
        """大きい1文字漢字行（氏名の一部「雅」など）の直右に未検出の横棒漢字（「一」等）が
        残っている場合、その水平帯を認識モデル単独で読み直して補完する。"""
        if not hasattr(self.primary, "recognize_crop"):
            return lines
        import cv2
        from .textnorm import is_kanji
        H, W = img.shape[:2]
        gray = cv2.cvtColor(mask_solid_black_regions(img) if is_binary_derived(img) else img, cv2.COLOR_BGR2GRAY)
        ink = (gray < 180).astype(np.uint8)
        out = []
        for ln in lines:
            t = nfkc(ln.text).strip()
            x, y, w, h = ln.bbox
            if len(t) == 1 and is_kanji(t) and h >= max(36, int(H * 0.065)):
                rx0 = min(W, x + w + max(2, int(h * 0.06)))
                rx1 = min(W, x + w + int(h * 1.6))
                ry0, ry1 = max(0, y), min(H, y + h)
                # 右側領域に他行のbboxが既に重なっていないか確認
                occupied = any(
                    o is not ln and o.bbox[0] < rx1 and o.bbox[0] + o.bbox[2] > rx0
                    and o.bbox[1] < ry1 and o.bbox[1] + o.bbox[3] > ry0
                    for o in lines
                )
                if not occupied and rx1 > rx0 + 8:
                    sub = ink[ry0:ry1, rx0:rx1]
                    cols = np.where(sub.sum(axis=0) > 0)[0]
                    if cols.size >= max(8, int(h * 0.35)):
                        end_x = min(W, rx0 + int(cols[-1]) + max(6, int(h * 0.15)))
                        cy0 = max(0, y - max(4, int(h * 0.12)))
                        cy1 = min(H, y + h + max(4, int(h * 0.12)))
                        cx0 = max(0, x - max(4, int(h * 0.12)))
                        crop = img[cy0:cy1, cx0:end_x]
                        sc = float(np.clip(72 / max(h, 1), 1.0, 2.5))
                        big = cv2.resize(crop, None, fx=sc, fy=sc, interpolation=cv2.INTER_CUBIC)
                        big = cv2.copyMakeBorder(big, 12, 12, 16, 16, cv2.BORDER_CONSTANT, value=(255, 255, 255))
                        res = self.primary.recognize_crop(big)
                        if res is not None:
                            ntxt, nsc = res
                            ntxt = nfkc(ntxt).strip().replace(" ", "")
                            if 2 <= len(ntxt) <= 3 and ntxt.startswith(t) and all(is_kanji(c) for c in ntxt) and nsc >= 0.72:
                                out.append(OcrLine(ntxt, (x, y, end_x - x, h), min(ln.confidence or 0.9, nsc),
                                                   (ln.engine or "") + "+tail"))
                                continue
            out.append(ln)
        return out

    def refine_lines(self, img: np.ndarray, lines: list[OcrLine], max_lines: int = 24) -> list[OcrLine]:
        """1行ずつ切り出し、読みやすい文字の大きさに拡大して読み直す。元の読み取りより
        「もっともらしい」（ocrscore）ときだけ置き換える。名刺全体では段組み・ロゴ・文字サイズの混在で
        読み誤る行が、単独で読むと正しく読めることが多いため。"""
        import cv2
        from .ocrscore import score, has_suspicious_chars
        binary_like = is_binary_derived(img)
        out = []
        for idx, ln in enumerate(lines):
            x, y, w, h = ln.bbox
            suspicious = has_suspicious_chars(ln.text)
            confident = ln.confidence is not None and ln.confidence >= (0.96 if suspicious else 0.90)
            if idx >= max_lines or confident or "+reocr" in (ln.engine or "") or h < 4 or w < 8 \
                    or len(ln.text.strip()) < 2:
                out.append(ln)
                continue
            pad_y = min(max(4, int(h * 0.25)), 18)
            pad_x = max(6, int(h * 0.5))
            x0, y0 = max(0, x - pad_x), max(0, y - pad_y)
            x1, y1 = min(img.shape[1], x + w + pad_x), min(img.shape[0], y + h + pad_y)
            crop = img[y0:y1, x0:x1]
            sc = float(np.clip(56 / max(h, 1), 1.0, 4.0))
            big = cv2.resize(crop, None, fx=sc, fy=sc, interpolation=cv2.INTER_CUBIC)
            gray = cv2.cvtColor(big, cv2.COLOR_BGR2GRAY)
            if binary_like:
                # 2値由来画像: 重複二値化を避け、標準アンチエイリアス版＋わずかに文字を太らせた版の2系統で再推論
                smooth = cv2.GaussianBlur(gray, (3, 3), 0.65)
                v_std = np.clip(cv2.addWeighted(gray, 1.25, smooth, -0.25, 0), 0, 255).astype(np.uint8)
                v_thick = cv2.GaussianBlur(cv2.erode(gray, np.ones((2, 2), np.uint8)), (3, 3), 0.7)
                variants = (v_std, v_thick)
            else:
                gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4)).apply(gray)
                _, bw = cv2.threshold(cv2.GaussianBlur(gray, (3, 3), 0), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
                variants = (gray, bw)
            best_text, best = ln.text, score(ln.text)
            engines = [self.primary] + ([self.secondary] if self.secondary else [])
            for i, v in enumerate(variants):
                if i == 1 and best_text != ln.text and not has_suspicious_chars(best_text):
                    break      # 第1パスで十分に改善したら第2パスは省略（速度のため）
                v_bgr = cv2.copyMakeBorder(cv2.cvtColor(v, cv2.COLOR_GRAY2BGR), 24, 24, 24, 24,
                                           cv2.BORDER_CONSTANT, value=(255, 255, 255))
                for eng in engines:
                    try:
                        got = eng.recognize(v_bgr)
                    except Exception as e:
                        log.debug("refine failed: %s", e)
                        continue
                    # 切り出しに隣の行が入っても、元の行の中心帯に収まり高さも整合する結果だけを使う
                    band = [
                        g for g in got
                        if abs((g.bbox[1] + g.bbox[3] / 2 - 24) / sc + y0 - (y + h / 2)) < min(h * 0.45, 24)
                        and (g.bbox[3] / sc) <= h * 1.65
                    ]
                    text = " ".join(g.text for g in sorted(band, key=lambda g: g.bbox[0])).strip()
                    # 隣接行の巻き込みによる極端な文字数膨張を拒否
                    if len(ln.text.strip()) >= 6 and len(text) > max(len(ln.text.strip()) * 1.6 + 8, 24):
                        continue
                    if text and score(text) > best + 0.9:
                        best_text, best = text, score(text)
            if best_text != ln.text:
                out.append(OcrLine(best_text, ln.bbox, ln.confidence, (ln.engine or "") + "+line"))
            else:
                out.append(ln)
        return out

    # ---------- 1枚処理 ----------
    def process_card(self, card: np.ndarray, source_file: str = "", page: int = 0,
                     save: bool = True) -> CardRecord:
        img, lines, angle = self.orient_and_ocr(card)
        if getattr(self.cfg, "reocr_unread", True):
            lines = self._reocr_unread(img, lines)
            lines = self._recover_trailing_kanji(img, lines)
        if getattr(self.cfg, "refine_lines", True):
            lines = self.refine_lines(img, lines)
        self.last_image = img
        fields = parse_lines(lines)
        extras = self.validator.run(fields)
        if self.secondary:
            try:
                lines2 = self._ocr(self.secondary, img)
                fields2 = parse_lines(lines2)
                extras2 = self.validator.run(fields2)
                merge_engine_results(fields, fields2)
                for k, v in extras2.items():
                    extras.setdefault(k, v)
                lines = lines + lines2
            except Exception as e:  # 副エンジンの失敗で全体を止めない
                log.warning("secondary OCR failed: %s", e)

        rec = CardRecord(fields=fields, ocr_lines=lines, source_file=Path(source_file).name,
                         source_page=page)
        rec.extras.update({k: v for k, v in extras.items() if k in rec.extras})
        rec.extras["exchanged_on"] = rec.extras.get("exchanged_on") or dt.date.today().isoformat()
        if save:
            rel = Path(dt.date.today().strftime("%Y%m")) / f"{uuid.uuid4().hex}.png"
            imwrite(self.cfg.images_dir() / rel, img)
            rec.image_path = rel.as_posix()
            dups = self.db.find_duplicates(rec)
            rec.duplicate_of = dups[0][0] if dups else None
            self.db.insert(rec)
        return rec

    def process_page(self, page: np.ndarray, quads: Optional[list[np.ndarray]] = None,
                     source_file: str = "", page_no: int = 0, progress=None,
                     dpi: Optional[float | tuple[float, float]] = None) -> list[CardRecord]:
        quads = quads if quads is not None else self.detect(page, dpi=dpi)
        out = []
        for i, q in enumerate(quads):
            if progress:
                progress(i, len(quads))
            out.append(self.process_card(trim_border(warp_quad(page, q)), source_file, page_no))
        return out
