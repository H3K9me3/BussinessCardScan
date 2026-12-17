"""画像の読み書き。

注意: cv2.imread / cv2.imwrite は Windows で日本語パスを扱えないため、
必ず np.fromfile + cv2.imdecode / cv2.imencode + tofile を使う。
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional
import numpy as np
import cv2

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
PDF_EXTS = {".pdf"}


def imread(path: str | Path) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"画像を読み込めません: {Path(path).name}")
    return img


def imwrite(path: str | Path, img: np.ndarray) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ext = path.suffix.lower() or ".png"
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        raise ValueError(f"画像を書き込めません: {path.name}")
    buf.tofile(str(path))


def _extract_pil_dpi(im) -> Optional[tuple[float, float]]:
    """Pillow Image から有効な (dpi_x, dpi_y) を抽出する（inch 換算済み）。"""
    dpi = im.info.get("dpi")
    if isinstance(dpi, (tuple, list)) and len(dpi) >= 2:
        try:
            dx, dy = float(dpi[0]), float(dpi[1])
            if 50.0 <= dx <= 2400.0 and 50.0 <= dy <= 2400.0:
                return (dx, dy)
        except (TypeError, ValueError):
            pass
    tags = getattr(im, "tag_v2", None)
    if tags is not None and 282 in tags and 283 in tags:
        try:
            dx, dy = float(tags[282]), float(tags[283])
            unit = int(tags.get(296, 2))  # 2=inch, 3=cm
            if unit == 3:
                dx, dy = dx * 2.54, dy * 2.54
            if 50.0 <= dx <= 2400.0 and 50.0 <= dy <= 2400.0:
                return (dx, dy)
        except (TypeError, ValueError):
            pass
    return None


def read_image_dpi(path: str | Path) -> Optional[tuple[float, float]]:
    """画像ファイル（TIFF/PNG/JPEG等）のDPIメタデータを取得する。未設定なら None。"""
    try:
        from PIL import Image
        with Image.open(str(path)) as im:
            return _extract_pil_dpi(im)
    except Exception:
        return None


def load_pages_with_meta(path: str | Path, pdf_dpi: int = 300) -> list[tuple[np.ndarray, dict]]:
    """画像またはPDFを読み込み、ページごとの (BGR画像, メタ情報dict) のリストを返す。
    メタ情報には 'dpi' ((dx, dy) または None) と 'is_binary' (bool) を含む。"""
    path = Path(path)
    ext = path.suffix.lower()
    if ext in PDF_EXTS:
        import pypdfium2 as pdfium  # Apache-2.0 / BSD
        pdf = pdfium.PdfDocument(str(path))
        pages = []
        try:
            for i in range(len(pdf)):
                pil = pdf[i].render(scale=pdf_dpi / 72).to_pil().convert("RGB")
                bgr = cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)
                pages.append((bgr, {"dpi": (float(pdf_dpi), float(pdf_dpi)),
                                    "is_binary": is_binary_image(bgr)}))
        finally:
            pdf.close()
        return pages
    if ext in (".tif", ".tiff"):
        try:
            from PIL import Image, ImageSequence
            pages = []
            with Image.open(str(path)) as im:
                for frame in ImageSequence.Iterator(im):
                    dpi = _extract_pil_dpi(frame) or _extract_pil_dpi(im)
                    is_1bit = frame.mode == "1"
                    rgb = frame.convert("RGB")
                    bgr = cv2.cvtColor(np.array(rgb), cv2.COLOR_RGB2BGR)
                    pages.append((bgr, {"dpi": dpi, "is_binary": is_1bit or is_binary_image(bgr)}))
            if pages:
                return pages
        except Exception:
            pass
        data = np.fromfile(str(path), dtype=np.uint8)
        ok, imgs = cv2.imdecodemulti(data, cv2.IMREAD_COLOR)
        if ok and imgs:
            dpi = read_image_dpi(path)
            return [(im, {"dpi": dpi, "is_binary": is_binary_image(im)}) for im in imgs]
    img = imread(path)
    return [(img, {"dpi": read_image_dpi(path), "is_binary": is_binary_image(img)})]


def load_pages(path: str | Path, pdf_dpi: int = 300) -> list[np.ndarray]:
    """画像またはPDFを読み込み、ページごとのBGR画像のリストを返す。
    TIFFのマルチページにも対応。"""
    return [img for img, _ in load_pages_with_meta(path, pdf_dpi=pdf_dpi)]


def _is_achromatic(img: np.ndarray) -> bool:
    if img.ndim == 2:
        return True
    h, w = img.shape[:2]
    step = max(1, max(h, w) // 256)
    s = img[::step, ::step]
    return int(np.max(np.abs(s[:, :, 0].astype(np.int16) - s[:, :, 1].astype(np.int16)))) <= 2 and \
        int(np.max(np.abs(s[:, :, 1].astype(np.int16) - s[:, :, 2].astype(np.int16)))) <= 2


def is_binary_image(img: np.ndarray) -> bool:
    """1-bit モノクロ2値画像（ユニーク輝度値が4値以下の無彩色画像）か判定する。"""
    if img is None or img.size == 0 or not _is_achromatic(img):
        return False
    gray = img if img.ndim == 2 else img[:, :, 0]
    h, w = gray.shape[:2]
    step = max(1, max(h, w) // 512)
    sample = gray[::step, ::step]
    return len(np.unique(sample)) <= 4


def is_binary_derived(img: np.ndarray) -> bool:
    """2値画像そのもの、または2値画像を回転・補間して得た高コントラスト無彩色画像か判定する。"""
    if img is None or img.size == 0 or not _is_achromatic(img):
        return False
    if is_binary_image(img):
        return True
    gray = img if img.ndim == 2 else img[:, :, 0]
    h, w = gray.shape[:2]
    step = max(1, max(h, w) // 512)
    s = gray[::step, ::step]
    mid_ratio = float(np.mean((s > 20) & (s < 235)))
    dark_ratio = float(np.mean(s <= 20))
    bright_ratio = float(np.mean(s >= 235))
    return mid_ratio < 0.06 and dark_ratio >= 0.002 and bright_ratio >= 0.45


def mask_solid_black_regions(img: np.ndarray) -> np.ndarray:
    """名刺端の大きな黒ベタ塊（デザイン帯・角の濃色装飾）だけを白でマスクする。
    通常の文字・太字ロゴのストローク幅より大きいカーネルでオープニングを行うため、
    黒帯に近接・接触する細い文字（手書き番号等）を巻き込まずに黒帯だけを除去できる。"""
    h, w = img.shape[:2]
    if min(h, w) < 100:
        return img
    gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    dark = (gray < 90).astype(np.uint8) * 255
    k = max(19, int(round(min(h, w) * 0.036))) | 1
    ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    solid = cv2.morphologyEx(dark, cv2.MORPH_OPEN, ker)
    if not np.any(solid):
        return img
    n, labels, stats, _ = cv2.connectedComponentsWithStats(solid, connectivity=8)
    edge_tol = max(8, int(min(h, w) * 0.03))
    card_area = float(h * w)
    wipe = np.zeros((h, w), np.uint8)
    for i in range(1, n):
        x, y, cw, ch, area = stats[i]
        touches_edge = (x <= edge_tol or y <= edge_tol or
                        x + cw >= w - edge_tol or y + ch >= h - edge_tol)
        if (touches_edge and area >= card_area * 0.006) or area >= card_area * 0.025:
            wipe[labels == i] = 255
    if not np.any(wipe):
        return img
    # エッジの1〜2pxの黒残りを抑えるためわずかに膨張（ただし元から暗い画素に限定）
    wipe = cv2.dilate(wipe, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))) & dark
    out = img.copy()
    if out.ndim == 2:
        out[wipe > 0] = 255
    else:
        out[wipe > 0] = (255, 255, 255)
    return out


def order_quad(pts: np.ndarray) -> np.ndarray:
    """4点を 左上・右上・右下・左下 の時計回り順に並べる（±45°回転でも頂点が重複しない）。"""
    pts = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    center = pts.mean(axis=0)
    angles = np.arctan2(pts[:, 1] - center[1], pts[:, 0] - center[0])
    ordered = pts[np.argsort(angles)]
    sums = ordered[:, 0] + ordered[:, 1]
    start = int(min(range(4), key=lambda i: (round(float(sums[i]), 3),
                                             float(ordered[i, 1]), float(ordered[i, 0]))))
    return np.roll(ordered, -start, axis=0).astype(np.float32)


def warp_quad(img: np.ndarray, quad: np.ndarray) -> np.ndarray:
    """四角形領域を射影変換で長方形に切り出す。
    1-bit 2値画像の場合は 2倍スーパーサンプリング＋アンチエイリアスで細字の欠損を防ぐ。"""
    q = order_quad(quad)
    w = int(round(max(np.linalg.norm(q[0] - q[1]), np.linalg.norm(q[3] - q[2]))))
    h = int(round(max(np.linalg.norm(q[0] - q[3]), np.linalg.norm(q[1] - q[2]))))
    w, h = max(w, 10), max(h, 10)
    if is_binary_image(img):
        H, W = img.shape[:2]
        pad = 16
        x0 = max(0, int(np.floor(q[:, 0].min())) - pad)
        y0 = max(0, int(np.floor(q[:, 1].min())) - pad)
        x1 = min(W, int(np.ceil(q[:, 0].max())) + pad)
        y1 = min(H, int(np.ceil(q[:, 1].max())) + pad)
        if x1 > x0 + 4 and y1 > y0 + 4:
            roi = img[y0:y1, x0:x1]
            ss = 2
            roi_up = cv2.resize(roi, None, fx=ss, fy=ss, interpolation=cv2.INTER_CUBIC)
            roi_up = cv2.GaussianBlur(roi_up, (3, 3), 0.6)
            q_up = (q - np.array([x0, y0], dtype=np.float32)) * ss
            dw, dh = w * ss, h * ss
            dst_up = np.array([[0, 0], [dw - 1, 0], [dw - 1, dh - 1], [0, dh - 1]], dtype=np.float32)
            m = cv2.getPerspectiveTransform(q_up, dst_up)
            warped_up = cv2.warpPerspective(roi_up, m, (dw, dh), flags=cv2.INTER_CUBIC,
                                            borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))
            return cv2.resize(warped_up, (w, h), interpolation=cv2.INTER_AREA)
    dst = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
    m = cv2.getPerspectiveTransform(q, dst)
    return cv2.warpPerspective(img, m, (w, h), flags=cv2.INTER_CUBIC,
                               borderMode=cv2.BORDER_REPLICATE)


def rotate90(img: np.ndarray, deg: int) -> np.ndarray:
    deg %= 360
    if deg == 0:
        return img
    code = {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180,
            270: cv2.ROTATE_90_COUNTERCLOCKWISE}[deg]
    return cv2.rotate(img, code)


def prepare_for_ocr(img: np.ndarray, target_width: int = 2000,
                    enhance: bool = True) -> tuple[np.ndarray, float]:
    """OCR前処理: 長辺を target_width に合わせて拡大し、コントラスト補正する。
    1-bit 2値由来画像では重複二値化・CLAHEを避け、黒帯マスク＋疑似グレースケール化（再アンチエイリアス）
    と微弱ストローク補修を行う。
    戻り値: (処理後画像, 拡大率)。OCR結果の座標は拡大率で割って元画像座標に戻す。"""
    binary_like = is_binary_derived(img)
    src = mask_solid_black_regions(img) if binary_like else img
    h, w = src.shape[:2]
    scale = target_width / max(w, h)
    if abs(scale - 1.0) > 0.05:
        interp = cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA
        src = cv2.resize(src, None, fx=scale, fy=scale, interpolation=interp)
    else:
        scale = 1.0
    gray = cv2.cvtColor(src, cv2.COLOR_BGR2GRAY) if src.ndim == 3 else src
    if binary_like:
        # 2値由来画像はCLAHEをスキップし、自然なアンチエイリアスエッジを復元する
        smooth = cv2.GaussianBlur(gray, (3, 3), 0.65)
        if enhance:
            sharp = cv2.addWeighted(gray, 1.25, smooth, -0.25, 0)
            gray = np.clip(sharp, 0, 255).astype(np.uint8)
        else:
            gray = smooth
    elif enhance:
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        gray = clahe.apply(gray)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR), scale

