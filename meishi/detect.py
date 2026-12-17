"""A4スキャン画像から名刺を検出し、四角形（4点）のリストを返す。

方針:
  1) 背景との明暗差（Otsu二値化）と 2) エッジ（Canny＋膨張）の2系統で輪郭を探し、
  面積・縦横比・充填率で名刺らしいものだけ残し、重複を除く。
  白い名刺を白い原稿台でスキャンすると境界が出にくいので、
  黒い紙を名刺の上にかぶせてスキャンするのが最も確実（README参照）。
  検出漏れ・誤検出はUIで手修正できる前提。
"""
from __future__ import annotations

from typing import Optional
import numpy as np
import cv2

from .imaging import is_binary_image, order_quad

# 名刺 91×55mm → 縦横比 約1.65。欧米サイズ 89×51 → 1.75。正方形名刺も一部あるので幅広く
MIN_ASPECT = 1.0
MAX_ASPECT = 2.2
CARD_LONG_MM = 91.0
CARD_SHORT_MM = 55.0


def _strip_border_frame(mask: np.ndarray) -> np.ndarray:
    """画像外周（4辺）に接するスキャン余白の白フチ／フレーム状領域を除去する。
    固定幅の黒塗りではなく連結成分の形状・辺接触で判定するため、
    100px超の不均一なスキャン余白も確実に除去しつつ、端に少し触れた名刺本体は残せる。"""
    h, w = mask.shape[:2]
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n <= 1:
        return mask
    out = mask.copy()
    for i in range(1, n):
        x, y, cw, ch, area = stats[i]
        touch_l = x == 0
        touch_t = y == 0
        touch_r = x + cw >= w
        touch_b = y + ch >= h
        n_edges = int(touch_l) + int(touch_t) + int(touch_r) + int(touch_b)
        if n_edges == 0:
            continue
        is_multi_edge_frame = n_edges >= 2 and (cw >= w * 0.45 or ch >= h * 0.45)
        fill = area / max(float(cw * ch), 1.0)
        is_edge_strip = (cw >= w * 0.60 or ch >= h * 0.60) and (fill < 0.55 or min(cw, ch) <= min(h, w) * 0.08)
        if is_multi_edge_frame or is_edge_strip:
            out[labels == i] = 0
    return out


def _expected_dims_from_dpi(dpi: Optional[float | tuple[float, float]], scale: float) -> Optional[tuple[float, float]]:
    """DPIメタデータから縮小座標系での標準名刺サイズ (長辺px, 短辺px) を計算する。"""
    if dpi is None:
        return None
    if isinstance(dpi, (tuple, list)):
        d = (float(dpi[0]) + float(dpi[1])) * 0.5
    else:
        d = float(dpi)
    if not (50.0 <= d <= 2400.0):
        return None
    return (CARD_LONG_MM / 25.4 * d * scale, CARD_SHORT_MM / 25.4 * d * scale)


def _is_clean_quad(approx: np.ndarray) -> bool:
    """4頂点近似が台形歪みのない長方形に十分近いか判定する。"""
    if len(approx) != 4 or not cv2.isContourConvex(approx):
        return False
    q = order_quad(approx.reshape(4, 2))
    sides = [float(np.linalg.norm(q[(i + 1) % 4] - q[i])) for i in range(4)]
    if min(sides) < 5.0:
        return False
    if min(sides[0], sides[2]) / max(sides[0], sides[2]) < 0.94:
        return False
    if min(sides[1], sides[3]) / max(sides[1], sides[3]) < 0.94:
        return False
    for i in range(4):
        v1 = q[(i - 1) % 4] - q[i]
        v2 = q[(i + 1) % 4] - q[i]
        cos_a = float(np.dot(v1, v2) / max(np.linalg.norm(v1) * np.linalg.norm(v2), 1e-6))
        deg = float(np.degrees(np.arccos(np.clip(cos_a, -1.0, 1.0))))
        if not (84.0 <= deg <= 96.0):
            return False
    return True


def _dominant_axis_angle(contour: np.ndarray) -> float:
    """輪郭の支配的な直交2軸の角度 θ ∈ [0, π/2) を角度ヒストグラムで高精度に推定する。
    角欠けによる斜め辺の影響を排除するため、最頻値ビン周辺（±6°）の辺だけで重み付き平均を取る。"""
    peri = cv2.arcLength(contour, True)
    poly = cv2.approxPolyDP(contour, 0.004 * peri, True).reshape(-1, 2).astype(np.float64)
    if len(poly) < 3:
        _, _, ang = cv2.minAreaRect(contour)
        return float(np.radians(ang) % (np.pi / 2))
    min_len = max(8.0, 0.01 * peri)
    segs: list[tuple[float, float]] = []
    n_bins = 180  # 0.5° 刻み
    hist = np.zeros(n_bins, dtype=np.float64)
    half_pi = np.pi / 2.0
    for i in range(len(poly)):
        dx, dy = poly[(i + 1) % len(poly)] - poly[i]
        length = float(np.hypot(dx, dy))
        if length < min_len:
            continue
        ang = float(np.arctan2(dy, dx) % half_pi)
        segs.append((ang, length))
        b = int(ang / half_pi * n_bins) % n_bins
        hist[b] += length
    if not segs:
        _, _, ang = cv2.minAreaRect(contour)
        return float(np.radians(ang) % half_pi)
    # 循環平滑化してピーク角を特定
    kernel = np.array([0.15, 0.20, 0.30, 0.20, 0.15])
    pad = np.concatenate([hist[-2:], hist, hist[:2]])
    smooth = np.convolve(pad, kernel, mode="valid")
    peak_ang = (int(np.argmax(smooth)) + 0.5) / n_bins * half_pi
    # ピーク周辺 ±6° の辺だけで 4倍角の円周平均を取り高精度化
    tol = np.radians(6.0)
    sin_sum = cos_sum = 0.0
    for ang, length in segs:
        diff = abs(ang - peak_ang)
        diff = min(diff, half_pi - diff)
        if diff <= tol:
            sin_sum += length * float(np.sin(4.0 * ang))
            cos_sum += length * float(np.cos(4.0 * ang))
    if abs(sin_sum) + abs(cos_sum) < 1e-6:
        return peak_ang
    return float((np.arctan2(sin_sum, cos_sum) / 4.0) % half_pi)


def _reconstruct_card_quad(contour: np.ndarray, exp_dims: Optional[tuple[float, float]],
                           img_shape: tuple[int, int], expand_ratio: float = 0.0) -> np.ndarray:
    """角欠けのある輪郭から支配的直交2軸と期待名刺寸法を用いて完全な長方形（4×2）を復元する。"""
    h, w = img_shape
    theta = _dominant_axis_angle(contour)
    u = np.array([np.cos(theta), np.sin(theta)], dtype=np.float64)
    v = np.array([-np.sin(theta), np.cos(theta)], dtype=np.float64)
    pts = contour.reshape(-1, 2).astype(np.float64)
    pu = pts @ u
    pv = pts @ v
    u0, u1 = float(pu.min()), float(pu.max())
    v0, v1 = float(pv.min()), float(pv.max())
    if (u1 - u0) < (v1 - v0):
        u, v = v, -u
        pu, pv = pv, -pu
        u0, u1 = float(pu.min()), float(pu.max())
        v0, v1 = float(pv.min()), float(pv.max())

    du, dv = u1 - u0, v1 - v0
    reconstructed = False
    if exp_dims is not None:
        exp_l, exp_s = exp_dims
        tol_u = max(4.0, 0.02 * du)
        tol_v = max(4.0, 0.02 * dv)

        def _span(vals: np.ndarray) -> float:
            return float(vals.max() - vals.min()) if vals.size >= 2 else 0.0

        # 辺の支持長（輪郭点がその辺に沿ってどれだけ乗っているか）が小さい側を「欠け側」とみなして外挿
        if 0.68 * exp_l <= du < 0.975 * exp_l:
            sup_u0 = _span(pv[pu <= u0 + tol_u])
            sup_u1 = _span(pv[pu >= u1 - tol_u])
            if sup_u0 >= sup_u1:
                u1 = u0 + exp_l
            else:
                u0 = u1 - exp_l
            reconstructed = True
        if 0.68 * exp_s <= dv < 0.975 * exp_s:
            sup_v0 = _span(pu[pv <= v0 + tol_v])
            sup_v1 = _span(pu[pv >= v1 - tol_v])
            if sup_v0 >= sup_v1:
                v1 = v0 + exp_s
            else:
                v0 = v1 - exp_s
            reconstructed = True

    margin = max(expand_ratio, 0.015 if reconstructed else 0.0)
    if margin > 0:
        du, dv = u1 - u0, v1 - v0
        u0 -= du * margin
        u1 += du * margin
        v0 -= dv * margin
        v1 += dv * margin

    corners = np.array([
        u0 * u + v0 * v,
        u1 * u + v0 * v,
        u1 * u + v1 * v,
        u0 * u + v1 * v,
    ], dtype=np.float32)
    corners[:, 0] = np.clip(corners[:, 0], 0.0, float(w - 1))
    corners[:, 1] = np.clip(corners[:, 1], 0.0, float(h - 1))
    return order_quad(corners)


def _candidates_from_mask(mask: np.ndarray, area_min: float, area_max: float,
                          exp_dims: Optional[tuple[float, float]] = None,
                          allow_cut_corners: bool = False) -> list[np.ndarray]:
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    h, w = mask.shape[:2]
    intact_dims: list[tuple[float, float]] = []
    valid_contours: list[tuple[np.ndarray, float, float, float]] = []

    for c in contours:
        area = cv2.contourArea(c)
        if area < area_min or area > area_max:
            continue
        rect = cv2.minAreaRect(c)
        (rw, rh) = rect[1]
        if rw < 1 or rh < 1:
            continue
        aspect = max(rw, rh) / min(rw, rh)
        if not (MIN_ASPECT <= aspect <= MAX_ASPECT):
            continue
        solidity = area / (rw * rh)
        hull_area = cv2.contourArea(cv2.convexHull(c))
        hull_sol = area / max(hull_area, 1e-6)
        min_sol = 0.65 if (allow_cut_corners and hull_sol >= 0.88) else 0.80
        if solidity < min_sol:
            continue
        valid_contours.append((c, area, solidity, max(rw, rh)))
        if solidity >= 0.96 and 1.50 <= aspect <= 1.80:
            intact_dims.append((float(max(rw, rh)), float(min(rw, rh))))

    # DPIが無い場合でも、同一ページ内の健全な長方形カードの中央値寸法を角欠け補完の基準に使う
    eff_dims = exp_dims
    if eff_dims is None and intact_dims:
        eff_dims = (float(np.median([d[0] for d in intact_dims])),
                    float(np.median([d[1] for d in intact_dims])))

    out = []
    for c, area, solidity, _ in valid_contours:
        peri = cv2.arcLength(c, True)
        approx = cv2.approxPolyDP(c, 0.015 * peri, True)
        clean = _is_clean_quad(approx) and solidity >= 0.96
        if clean:
            quad = order_quad(approx.reshape(4, 2))
            if eff_dims is not None and allow_cut_corners:
                # 健全に見えても片側が欠けて短い場合は補完する
                s0 = float(np.linalg.norm(quad[1] - quad[0]))
                s1 = float(np.linalg.norm(quad[2] - quad[1]))
                if max(s0, s1) < eff_dims[0] * 0.96 or min(s0, s1) < eff_dims[1] * 0.96:
                    quad = _reconstruct_card_quad(c, eff_dims, (h, w), expand_ratio=0.015)
        elif allow_cut_corners or solidity < 0.96:
            quad = _reconstruct_card_quad(c, eff_dims, (h, w),
                                          expand_ratio=0.015 if allow_cut_corners else 0.0)
        else:
            quad = order_quad(cv2.boxPoints(cv2.minAreaRect(c)))
        out.append(quad.astype(np.float32))
    return out


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    ra = cv2.boundingRect(a.astype(np.int32))
    rb = cv2.boundingRect(b.astype(np.int32))
    x1, y1 = max(ra[0], rb[0]), max(ra[1], rb[1])
    x2 = min(ra[0] + ra[2], rb[0] + rb[2])
    y2 = min(ra[1] + ra[3], rb[1] + rb[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    union = ra[2] * ra[3] + rb[2] * rb[3] - inter
    return inter / union if union else 0.0


def _nms(quads: list[np.ndarray], thr: float = 0.5) -> list[np.ndarray]:
    quads = sorted(quads, key=lambda q: -cv2.contourArea(q))
    kept: list[np.ndarray] = []
    for q in quads:
        if all(_iou(q, k) < thr for k in kept):
            kept.append(q)
    return kept


def _sort_reading_order(quads: list[np.ndarray]) -> list[np.ndarray]:
    """上の行から、行内は左から右へ並べる。"""
    if not quads:
        return quads
    centers = [q.mean(axis=0) for q in quads]
    heights = [cv2.boundingRect(q.astype(np.int32))[3] for q in quads]
    row_tol = float(np.median(heights)) * 0.5
    idx = sorted(range(len(quads)), key=lambda i: centers[i][1])
    rows: list[list[int]] = []
    for i in idx:
        if rows and abs(centers[i][1] - np.mean([centers[j][1] for j in rows[-1]])) < row_tol:
            rows[-1].append(i)
        else:
            rows.append([i])
    ordered = []
    for r in rows:
        ordered += [quads[i] for i in sorted(r, key=lambda i: centers[i][0])]
    return ordered


def _component_masks(mask: np.ndarray):
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    for i in range(1, n):
        yield stats[i, cv2.CC_STAT_AREA], (labels == i).astype(np.uint8) * 255


def _split_merged(mask: np.ndarray, unit: float, area_min: float, area_max: float,
                  depth: int = 0, exp_dims: Optional[tuple[float, float]] = None,
                  allow_cut_corners: bool = False) -> list[np.ndarray]:
    """名刺1枚分（unit）より明らかに大きい塊を、収縮させて1枚ずつに切り分ける。
    名刺を詰めて並べると、隙間をまたいで隣同士がつながってしまうため。
    切り分けた断片がまだ複数枚分の大きさなら、さらに切り分ける（再帰）。"""
    out = []
    for area, comp in _component_masks(mask):
        if area < unit * 1.6:
            if depth:
                out += _candidates_from_mask(comp, area_min, area_max, exp_dims, allow_cut_corners)
            continue
        if depth >= 4:
            continue
        for k in (3, 5, 7, 9, 13, 17, 23, 31):
            ker = cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))
            parts = [c for a, c in _component_masks(cv2.erode(comp, ker)) if a > unit * 0.35]
            if len(parts) >= 2:
                for part in parts:
                    back = cv2.dilate(part, ker) & comp
                    out += _split_merged(back, unit, area_min, area_max, depth + 1,
                                         exp_dims, allow_cut_corners)
                break
    return out


def detect_cards(img: np.ndarray, min_area_ratio: float = 0.002,
                 max_area_ratio: float = 0.6,
                 dpi: Optional[float | tuple[float, float]] = None) -> list[np.ndarray]:
    """名刺の四角形（元画像座標・float32 4×2）のリストを読み順で返す。
    A4・A3・それ以外の大きさでも動く（DPIメタデータまたはページ内の候補中央値から名刺寸法を推定する）。"""
    H, W = img.shape[:2]
    binary = is_binary_image(img)
    # 長辺2600px程度で処理（A3を300dpiでスキャンしても名刺の隙間2mmが約12pxで残る）
    scale = min(1.0, 2600 / max(H, W))
    small = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else img
    h, w = small.shape[:2]
    area_min, area_max = h * w * min_area_ratio, h * w * max_area_ratio
    exp_dims = _expected_dims_from_dpi(dpi, scale)

    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    white_ratio = float(np.mean(gray > 128))
    masks: list[np.ndarray] = []

    if binary and white_ratio < 0.65:
        # 1-bit 黒背景モード: 外周白フチを除去した上で文字穴を閉じて名刺領域を抽出
        raw_white = (gray > 128).astype(np.uint8) * 255
        clean_white = _strip_border_frame(raw_white)
        closed = cv2.morphologyEx(clean_white, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
        closed = cv2.morphologyEx(closed, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        masks.append(closed)
        allow_cut = True
    else:
        blur = cv2.GaussianBlur(gray, (5, 5), 0)
        allow_cut = False

        # (1) 明暗差：背景が暗い場合（黒い紙をかぶせた場合）に強い
        _, th = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        for idx_m, m in enumerate((th, 255 - th)):
            m_clean = _strip_border_frame(m) if idx_m == 0 else m
            m2 = cv2.morphologyEx(m_clean, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
            masks.append(cv2.morphologyEx(m2, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)))

        # (1b) 明るい画素だけで二値化：薄いグレーの原稿台と白い名刺を分ける
        #      （名刺を詰めて並べると背景の面積が小さくなり、(1)では「文字/それ以外」で分かれてしまうため）
        bright = blur[blur > 128]
        if bright.size > 1000:
            t2, _ = cv2.threshold(bright.reshape(-1, 1), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            if 8 <= float(np.percentile(bright, 90)) - t2:      # 明るさに差があるときだけ
                m = (cv2.GaussianBlur(gray, (0, 0), 3) > t2).astype(np.uint8) * 255
                m = _strip_border_frame(m)
                m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
                masks.append(cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)))

        # (2) エッジ：白背景に白い名刺でも、影や紙端のわずかな段差を拾う
        for lo, hi in ((10, 40), (30, 100)):
            edges = cv2.Canny(blur, lo, hi)
            edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=2)
            # 名刺内部の文字で穴だらけになるので、輪郭を塗りつぶしてから評価
            cnts, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            filled = np.zeros_like(edges)
            cv2.drawContours(filled, cnts, -1, 255, thickness=cv2.FILLED)
            masks.append(cv2.morphologyEx(filled, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8)))

    cands: list[np.ndarray] = []
    for m in masks:
        cands += _candidates_from_mask(m, area_min, area_max, exp_dims=exp_dims,
                                       allow_cut_corners=allow_cut)

    # 名刺1枚の面積を推定（名刺らしい縦横比の候補の中央値）。
    # 全部つながって候補が取れない場合に備え、DPIまたは用紙A4/A3仮定の面積でも切り分けを試す
    unit = _unit_area(cands)
    if not unit and exp_dims is not None:
        unit = exp_dims[0] * exp_dims[1]
    hyps = [unit] if unit and len(cands) >= 4 else [u for u in (unit, *_paper_units(h, w)) if u]
    for u in hyps:
        for m in masks:
            cands += _split_merged(m, u, area_min, area_max, exp_dims=exp_dims,
                                   allow_cut_corners=allow_cut)
    unit = _unit_area(cands) or unit
    if unit:
        # ロゴや印刷物の一部など、名刺より明らかに小さいものを除く
        cands = [q for q in cands if cv2.contourArea(q) >= unit * 0.45]

    quads = _nms(cands, 0.4)
    # 他の候補を内包する大きな候補（複数枚をまとめた枠）を除く
    quads = [q for q in quads if not any(
        k is not q and cv2.contourArea(k) < cv2.contourArea(q) * 0.7
        and _iou(k, q) > 0.15 and _contains(q, k) for k in quads)]
    if unit:
        quads = [q for q in quads if cv2.contourArea(q) <= unit * 1.6]
    # 白背景フォールバック: 輪郭・エッジで1枚も検出できない白地スキャンでは文字塊クラスタリングで検出
    if not quads and float(np.mean(gray > 220)) >= 0.80:
        from .detect_white import detect_cards_white_bg
        quads = detect_cards_white_bg(small, binary=binary, exp_dims=exp_dims)
    quads = [q / scale for q in quads]
    return _sort_reading_order(quads)


def _paper_units(h: int, w: int) -> list[float]:
    """用紙が A4 / A3 だと仮定したときの名刺（91×55mm）1枚の面積[px²]。縦横比がA判（√2）に近いときだけ。"""
    long_px, short_px = max(h, w), min(h, w)
    if not 1.30 <= long_px / max(short_px, 1) <= 1.50:
        return []
    return [(91 * 55) * (long_px / long_mm) ** 2 for long_mm in (297, 420)]



def _unit_area(cands: list[np.ndarray]) -> float:
    areas = []
    for q in cands:
        (_, _), (rw, rh), _ = cv2.minAreaRect(q)
        if rw > 1 and rh > 1 and 1.4 <= max(rw, rh) / min(rw, rh) <= 1.95:
            areas.append(rw * rh)
    if not areas:
        return 0.0
    areas.sort()
    # 大きい側（2枚つながった塊）に引っ張られないよう、下側の中央値を使う
    return float(np.median(areas[: max(1, (len(areas) + 1) // 2 + len(areas) // 4)]))


def _contains(outer: np.ndarray, inner: np.ndarray) -> bool:
    c = inner.mean(axis=0)
    return cv2.pointPolygonTest(outer.astype(np.float32), (float(c[0]), float(c[1])), False) >= 0


def whole_image_quad(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    return np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)


def looks_like_single_card(img: np.ndarray) -> bool:
    """画像そのものが名刺1枚か（縦横比が名刺に近い）。単票取込の自動判定用。"""
    h, w = img.shape[:2]
    a = max(w, h) / min(w, h)
    return 1.45 <= a <= 1.9


def detect_at(img: np.ndarray, x: float, y: float, known: list[np.ndarray] | None = None) -> np.ndarray:
    """クリックした点を含む名刺の枠を探す（取りこぼした名刺をクリックで追加する用途）。
    1) クリック周辺だけを切り出して通常の検出 → 2) クリック点からの塗りつぶし → 3) 標準サイズの枠、の順に試す。"""
    H, W = img.shape[:2]
    known = known or []
    if known:
        unit = float(np.median([cv2.contourArea(q.astype(np.float32)) for q in known]))
    else:
        units = _paper_units(H, W)
        unit = units[0] if units else (W * H) / 8
    long_side = (unit * 1.65) ** 0.5
    r = int(long_side * 1.25)
    x0, y0, x1, y1 = max(0, int(x) - r), max(0, int(y) - r), min(W, int(x) + r), min(H, int(y) + r)
    crop = img[y0:y1, x0:x1]
    off = np.array([x0, y0], np.float32)

    def plausible(q):
        a = cv2.contourArea(q.astype(np.float32))
        return 0.5 * unit <= a <= 1.6 * unit and \
            cv2.pointPolygonTest(q.astype(np.float32), (float(x), float(y)), False) >= 0

    # 1) 周辺だけで通常の検出
    for q in detect_cards(crop, min_area_ratio=0.05, max_area_ratio=0.95):
        q = q + off
        if plausible(q):
            return q.astype(np.float32)

    # 2) クリック点から似た明るさの領域を塗りつぶす（名刺の地色）
    gray = cv2.GaussianBlur(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), (0, 0), 3)
    # 文字を潰して地色だけにする
    gray = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    seed = (int(x) - x0, int(y) - y0)
    for tol in (6, 10, 16):
        mask = np.zeros((gray.shape[0] + 2, gray.shape[1] + 2), np.uint8)
        cv2.floodFill(gray.copy(), mask, seed, 255, tol, tol, cv2.FLOODFILL_MASK_ONLY | (255 << 8) | 4)
        m = mask[1:-1, 1:-1]
        cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if cnts:
            c = max(cnts, key=cv2.contourArea)
            q = cv2.boxPoints(cv2.minAreaRect(c)).astype(np.float32) + off
            if plausible(q):
                return q

    # 3) 見つからなければ標準サイズ（周りの名刺と同じ大きさ）の枠を置く。角をドラッグして合わせてもらう
    lw, sh = long_side, long_side / 1.65
    return np.array([[x - lw / 2, y - sh / 2], [x + lw / 2, y - sh / 2],
                     [x + lw / 2, y + sh / 2], [x - lw / 2, y + sh / 2]], np.float32)
