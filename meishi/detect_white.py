"""白背景（外周エッジ消失）スキャン向けのフォールバック名刺検出。

白い原稿台＋2値化などで名刺の外枠が画像から消失している場合、
  1) 黒ベタ装飾帯（角デザイン等）・極細スキャン影・ゴミを分離して文字画素のみ抽出
  2) 文字塊を空間クラスタリング（過大クラスタは狭半径で再分割）
  3) 近傍文字重心ヒストグラム＋固定幅投影プロファイル鋭度でテキスト行角 θ を高精度推定
  4) 同一カード内の補助ロゴ塊（バッジ等）を 91×55mm 枠内へ統合
  5) 隣接カードの文字を避けつつ標準名刺サイズ（91×55mm＋余白）の回転矩形を当てはめる
"""
from __future__ import annotations

import math
from typing import Optional

import cv2
import numpy as np

from .imaging import order_quad

CARD_LONG_MM = 91.0
CARD_SHORT_MM = 55.0


def _infer_expected_dims(h: int, w: int, exp_dims: Optional[tuple[float, float]],
                         text_mask: np.ndarray) -> tuple[float, float]:
    """DPI由来の期待名刺サイズが無い場合、A判用紙比と文字高さの中央値から A4 / A3 を推定する。"""
    if exp_dims is not None:
        return exp_dims
    long_px, short_px = max(h, w), min(h, w)
    if 1.30 <= long_px / max(short_px, 1) <= 1.50:
        # A4 (297mm) か A3 (420mm) かを、文字連結成分の中央値高さ（標準本文 ≈ 2.5〜3.5mm）で判定
        n, _, st, _ = cv2.connectedComponentsWithStats(text_mask, connectivity=8)
        hs = [st[i, cv2.CC_STAT_HEIGHT] for i in range(1, n)
              if 4 <= st[i, cv2.CC_STAT_HEIGHT] <= max(h, w) * 0.04 and st[i, cv2.CC_STAT_AREA] >= 6]
        med_h = float(np.median(hs)) if hs else 16.0
        best_mm = min((297.0, 420.0), key=lambda m: abs(med_h / (long_px / m) - 2.6))
        mm_px = long_px / best_mm
        return (CARD_LONG_MM * mm_px, CARD_SHORT_MM * mm_px)
    # A判以外は長辺の約1/4を名刺長辺の目安とする
    el = long_px * 0.25
    return (el, el * (CARD_SHORT_MM / CARD_LONG_MM))


def _extract_text_mask(gray: np.ndarray, binary: bool, exp_s: float) -> tuple[np.ndarray, np.ndarray]:
    """黒ベタ装飾帯・外周ゴミ・極細の紙端影を除いた文字マスクと文字重心一覧を返す。"""
    h, w = gray.shape[:2]
    mm_px = exp_s / CARD_SHORT_MM
    if binary:
        ink = (gray < 200).astype(np.uint8) * 255
    else:
        ath = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                    cv2.THRESH_BINARY_INV, 31, 18)
        ink = ath & ((gray < 185).astype(np.uint8) * 255)

    # 太さ > 3.2mm の黒ベタ装飾帯（角の濃色デザイン等）を分離して除去
    k_sol = max(9, int(round(3.2 * mm_px))) | 1
    solid = cv2.morphologyEx(ink, cv2.MORPH_OPEN,
                             cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_sol, k_sol)))
    if np.any(solid):
        solid_dil = cv2.dilate(solid, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
        ink = ink & (255 - solid_dil)

    n, lab, st, cent = cv2.connectedComponentsWithStats(ink, connectivity=8)
    text_mask = np.zeros_like(ink)
    min_area = max(4, int(round(0.12 * mm_px * mm_px)))
    glyph_cents = []
    for i in range(1, n):
        x, y, cw, ch, area = st[i]
        if x <= 3 or y <= 3 or x + cw >= w - 3 or y + ch >= h - 3:
            continue
        if area < min_area:
            continue
        fill = area / max(float(cw * ch), 1.0)
        # 紙端の1〜2pxの影線・罫線などの細長い成分を除外
        if max(cw, ch) > exp_s * 0.35 and fill < 0.08:
            continue
        if max(cw, ch) > exp_s * 0.60:
            continue
        text_mask[lab == i] = 255
        glyph_cents.append(cent[i])
    cents_arr = np.array(glyph_cents, dtype=np.float64) if glyph_cents else np.empty((0, 2), dtype=np.float64)
    return text_mask, cents_arr


def _estimate_text_angle(pts_xy: np.ndarray, cents: np.ndarray, mm_px: float) -> float:
    """文字塊のテキスト行方向 θ ∈ [0, 180°) を近傍文字重心ヒストグラム＋固定幅投影鋭度で推定する。"""
    n_bins = 180
    hist = np.zeros(n_bins, dtype=np.float64)
    max_d = 6.0 * mm_px
    min_d = 0.8 * mm_px
    if len(cents) >= 4:
        diff = cents[:, None, :] - cents[None, :, :]
        dist = np.hypot(diff[:, :, 0], diff[:, :, 1])
        np.fill_diagonal(dist, 1e9)
        for i in range(len(cents)):
            nbrs = np.argsort(dist[i])[:3]
            for j in nbrs:
                d = dist[i, j]
                if min_d <= d <= max_d:
                    dx, dy = cents[j] - cents[i]
                    ang = math.degrees(math.atan2(dy, dx)) % 180.0
                    hist[int(ang) % n_bins] += 1.0 / (d + 1.0)
    kernel = np.array([0.1, 0.2, 0.4, 0.2, 0.1])
    smooth = np.convolve(np.concatenate([hist[-2:], hist, hist[:2]]), kernel, mode="valid")
    nn_deg = float(np.argmax(smooth)) if smooth.max() > 0 else 0.0

    # 固定ビン幅の正規化投影プロファイル鋭度で ±10° → ±1.5° の2段階精密化
    p = pts_xy.astype(np.float64) - pts_xy.mean(axis=0)
    if len(p) > 8000:
        p = p[np.linspace(0, len(p) - 1, 8000, dtype=int)]
    step = max(1.5, 0.32 * mm_px)

    def _proj_score(deg: float) -> float:
        rad = math.radians(deg)
        proj = -p[:, 0] * math.sin(rad) + p[:, 1] * math.cos(rad)
        lo, hi = float(proj.min()), float(proj.max())
        nb = max(16, int(math.ceil((hi - lo) / step)))
        h1, _ = np.histogram(proj, bins=nb, range=(lo, lo + nb * step))
        h1 = h1.astype(np.float64) / max(float(h1.sum()), 1.0)
        return float(np.sum(h1 ** 2)) + 2.0 * float(np.sum(np.diff(h1) ** 2))

    search_range = np.arange(-10.0, 10.1, 1.0) if smooth.max() > 0 else np.arange(0.0, 180.0, 2.0)
    base_angles = [((nn_deg + off) % 180.0) for off in search_range] if smooth.max() > 0 else list(search_range)
    best_d = max(base_angles, key=_proj_score)
    fine = [((best_d + off) % 180.0) for off in np.arange(-1.6, 1.61, 0.2)]
    return float(max(fine, key=_proj_score))


def _cluster_text_blobs(text_mask: np.ndarray, mm_px: float, exp_l: float, exp_s: float,
                        radii_mm: tuple[float, ...] = (12.0, 8.5, 6.0)) -> list[np.ndarray]:
    """文字マスクを膨張クラスタリングし、複数枚が結合した過大塊があれば狭半径で再帰分割する。"""
    min_px = max(60, int(0.002 * exp_l * exp_s))

    def _split(mask: np.ndarray, depth: int) -> list[np.ndarray]:
        r_mm = radii_mm[min(depth, len(radii_mm) - 1)]
        k = max(3, int(round(r_mm * mm_px))) | 1
        dil = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
        nc, clab, cst, _ = cv2.connectedComponentsWithStats(dil, connectivity=8)
        out: list[np.ndarray] = []
        for i in range(1, nc):
            x, y, cw, ch, _ = cst[i]
            sub_mask = (mask[y:y + ch, x:x + cw] > 0) & (clab[y:y + ch, x:x + cw] == i)
            ys, xs = np.where(sub_mask)
            if len(xs) < min_px:
                continue
            pts = np.column_stack([xs + x, ys + y]).astype(np.int32)
            (_, _), (rw, rh), _ = cv2.minAreaRect(pts.astype(np.float32))
            oversized = (max(rw, rh) > exp_l * 1.25) or (min(rw, rh) > exp_s * 1.35)
            if oversized and depth + 1 < len(radii_mm):
                roi = np.zeros((ch, cw), np.uint8)
                roi[sub_mask] = 255
                for sub_pts in _split(roi, depth + 1):
                    sub_pts[:, 0] += x
                    sub_pts[:, 1] += y
                    out.append(sub_pts)
            else:
                out.append(pts)
        return out

    return _split(text_mask, 0)


def detect_cards_white_bg(small: np.ndarray, binary: bool,
                          exp_dims: Optional[tuple[float, float]] = None) -> list[np.ndarray]:
    """白背景スキャン（縮小画像座標系）から文字塊クラスタリングで名刺の回転矩形リストを返す。"""
    h, w = small.shape[:2]
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    # まず仮の exp_s（DPI未指定時は A4/A3 中間目安）で文字マスクを抽出し、必要ならサイズ再推定
    init_exp_s = exp_dims[1] if exp_dims is not None else min(h, w) * 0.19
    text_mask, glyph_cents = _extract_text_mask(gray, binary, init_exp_s)
    if int((text_mask > 0).sum()) < 200:
        return []
    exp_l, exp_s = _infer_expected_dims(h, w, exp_dims, text_mask)
    if exp_dims is None and abs(exp_s - init_exp_s) / max(init_exp_s, 1.0) > 0.25:
        text_mask, glyph_cents = _extract_text_mask(gray, binary, exp_s)
    mm_px = exp_s / CARD_SHORT_MM

    clusters = _cluster_text_blobs(text_mask, mm_px, exp_l, exp_s)
    if not clusters:
        return []
    clusters.sort(key=lambda pts: -len(pts))

    # 主クラスタ（名刺本体）を作成しつつ、同一カード枠内に収まる補助ロゴ塊（バッジ等）を吸収する
    cards: list[dict] = []
    min_card_px = max(250, int(0.010 * exp_l * exp_s))

    for pts in clusters:
        absorbed = False
        for card in cards:
            u, v = card["u"], card["v"]
            pu_new = pts @ u
            pv_new = pts @ v
            nu0, nu1 = min(card["u0"], float(pu_new.min())), max(card["u1"], float(pu_new.max()))
            nv0, nv1 = min(card["v0"], float(pv_new.min())), max(card["v1"], float(pv_new.max()))
            is_small_sat = len(pts) < len(card["pts"]) * 0.35
            lim_l = exp_l * (1.12 if is_small_sat else 1.04)
            lim_s = exp_s * (1.12 if is_small_sat else 1.04)
            if (nu1 - nu0) <= lim_l and (nv1 - nv0) <= lim_s:
                card["u0"], card["u1"], card["v0"], card["v1"] = nu0, nu1, nv0, nv1
                card["pts"] = np.vstack([card["pts"], pts])
                absorbed = True
                break
        if absorbed:
            continue
        if len(pts) < min_card_px:
            continue
        # クラスタに属する文字重心を抽出してテキスト行角を推定
        x0, y0 = int(pts[:, 0].min()), int(pts[:, 1].min())
        x1, y1 = int(pts[:, 0].max()), int(pts[:, 1].max())
        # 単独カードはテキスト塊の長辺が名刺短辺の55%以上（約30mm以上）あることを要求し、孤立バッジ誤検出を防ぐ
        if max(x1 - x0, y1 - y0) < exp_s * 0.55:
            continue
        if len(glyph_cents):
            in_box = ((glyph_cents[:, 0] >= x0) & (glyph_cents[:, 0] <= x1) &
                      (glyph_cents[:, 1] >= y0) & (glyph_cents[:, 1] <= y1))
            c_in = glyph_cents[in_box]
        else:
            c_in = glyph_cents
        if len(c_in) < 8:
            continue
        deg = _estimate_text_angle(pts, c_in, mm_px)
        rad = math.radians(deg)
        u = np.array([math.cos(rad), math.sin(rad)], dtype=np.float64)
        v = np.array([-math.sin(rad), math.cos(rad)], dtype=np.float64)
        pu, pv = pts @ u, pts @ v
        cards.append({
            "u": u, "v": v,
            "u0": float(pu.min()), "u1": float(pu.max()),
            "v0": float(pv.min()), "v1": float(pv.max()),
            "pts": pts,
        })

    # 各カードのテキスト領域を中心に標準名刺サイズ（91×55mm + 3%余白）の回転矩形を当てはめる
    pad = 2.0 * mm_px
    quads: list[np.ndarray] = []
    for idx, card in enumerate(cards):
        u, v = card["u"], card["v"]
        u0, u1, v0, v1 = card["u0"], card["u1"], card["v0"], card["v1"]
        du, dv = u1 - u0, v1 - v0
        # 縦型名刺（行方向 u より段方向 v が長い）なら長短軸を入れ替え
        if dv > exp_s * 1.05 and du <= exp_s * 1.05:
            tgt_u, tgt_v = max(du + 2 * pad, exp_s * 1.03), max(dv + 2 * pad, exp_l * 1.03)
        else:
            tgt_u, tgt_v = max(du + 2 * pad, exp_l * 1.03), max(dv + 2 * pad, exp_s * 1.03)
        uc, vc = (u0 + u1) * 0.5, (v0 + v1) * 0.5
        bu0, bu1 = uc - tgt_u * 0.5, uc + tgt_u * 0.5
        bv0, bv1 = vc - tgt_v * 0.5, vc + tgt_v * 0.5

        # 他カードの文字を巻き込まないように、自カードの文字範囲 [u0-pad, u1+pad] を保ちつつ枠を微調整
        for j, other in enumerate(cards):
            if j == idx:
                continue
            opts = other["pts"]
            if len(opts) > 400:
                opts = opts[::len(opts) // 400]
            opu = opts @ u
            opv = opts @ v
            inside = (opu > bu0) & (opu < bu1) & (opv > bv0) & (opv < bv1)
            if not np.any(inside):
                continue
            # 重なっている他カード文字から遠ざかる方向にシフト（自カード文字は切らない）
            o_u = float(np.median(opu[inside]))
            o_v = float(np.median(opv[inside]))
            if o_u > u1 + pad and o_u < bu1:
                shift = bu1 - (o_u - pad * 0.5)
                max_shift = (u0 - pad) - bu0
                if max_shift > 0:
                    s = min(shift, max_shift)
                    bu0 -= s
                    bu1 -= s
                else:
                    bu1 = max(u1 + pad, o_u - pad * 0.5)
            elif o_u < u0 - pad and o_u > bu0:
                shift = (o_u + pad * 0.5) - bu0
                max_shift = bu1 - (u1 + pad)
                if max_shift > 0:
                    s = min(shift, max_shift)
                    bu0 += s
                    bu1 += s
                else:
                    bu0 = min(u0 - pad, o_u + pad * 0.5)
            if o_v > v1 + pad and o_v < bv1:
                shift = bv1 - (o_v - pad * 0.5)
                max_shift = (v0 - pad) - bv0
                if max_shift > 0:
                    s = min(shift, max_shift)
                    bv0 -= s
                    bv1 -= s
                else:
                    bv1 = max(v1 + pad, o_v - pad * 0.5)
            elif o_v < v0 - pad and o_v > bv0:
                shift = (o_v + pad * 0.5) - bv0
                max_shift = bv1 - (v1 + pad)
                if max_shift > 0:
                    s = min(shift, max_shift)
                    bv0 += s
                    bv1 += s
                else:
                    bv0 = min(v0 - pad, o_v + pad * 0.5)

        corners = np.array([
            bu0 * u + bv0 * v,
            bu1 * u + bv0 * v,
            bu1 * u + bv1 * v,
            bu0 * u + bv1 * v,
        ], dtype=np.float32)
        corners[:, 0] = np.clip(corners[:, 0], 0.0, float(w - 1))
        corners[:, 1] = np.clip(corners[:, 1], 0.0, float(h - 1))
        quads.append(order_quad(corners))

    return quads
