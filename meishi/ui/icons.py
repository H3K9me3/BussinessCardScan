"""リボン用のアイコン（SVGをコードに内蔵。外部ファイル・外部通信なし）。

Fluent（Office）風の線画アイコン。24×24 の viewBox、線色は {c}、強調色は {a} に差し込む。
アイコンを足すときは ICONS に SVG の中身（<svg>タグの内側）を追加するだけでよい。
"""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, Qt, QRectF
from PySide6.QtGui import QIcon, QPixmap, QPainter
from PySide6.QtSvg import QSvgRenderer

LINE = "#3B3B3B"
ACCENT = "#0F6CBD"

_S = 'fill="none" stroke="{c}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"'
_A = 'fill="none" stroke="{a}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"'

ICONS: dict[str, str] = {
    # ファイル・取込
    "add_file": f'<path {_S} d="M6 3h8l4 4v14H6z"/><path {_S} d="M14 3v4h4"/><path {_A} d="M12 11v6M9 14h6"/>',
    "add_folder": f'<path {_S} d="M3 6h6l2 2h10v11H3z"/><path {_A} d="M12 11v6M9 14h6"/>',
    "remove_page": f'<path {_S} d="M6 3h8l4 4v14H6z"/><path {_S} d="M14 3v4h4"/><path {_A} d="M9 14h6"/>',
    "detect": f'<path {_S} d="M3 8V4h4M17 4h4v4M21 16v4h-4M7 20H3v-4"/><rect {_A} x="7" y="8" width="10" height="8" rx="1"/>',
    "add_frame": f'<rect {_S} x="3" y="5" width="13" height="10" rx="1" stroke-dasharray="2 2"/><path {_A} d="M18 14v6M15 17h6"/>',
    "delete_frame": f'<rect {_S} x="3" y="5" width="13" height="10" rx="1"/><path {_A} d="M16 15l5 5M21 15l-5 5"/>',
    "whole": f'<rect {_S} x="4" y="4" width="16" height="16" rx="1"/><rect {_A} x="6.5" y="6.5" width="11" height="11"/>',
    "single": f'<rect {_S} x="3" y="6" width="18" height="12" rx="1.5"/><path {_S} d="M6 10h6M6 13h9"/>',
    # OCR
    "ocr_page": f'<path {_S} d="M6 3h8l4 4v14H6z"/><path {_A} d="M10 11l5 3-5 3z"/>',
    "ocr_all": f'<path {_S} d="M9 3h10v14"/><rect {_S} x="5" y="6" width="10" height="15" rx="1"/><path d="M8.5 10.5l4.5 3-4.5 3z" fill="{{a}}"/>',
    "stop": f'<rect {_A} x="6" y="6" width="12" height="12" rx="1.5"/>',
    # 確認
    "confirm": f'<circle {_S} cx="12" cy="12" r="9"/><path {_A} d="M7.5 12.5l3 3 6-6.5"/>',
    "save": f'<path {_S} d="M4 4h13l3 3v13H4z"/><path {_S} d="M8 4v5h8V4M7 20v-6h10v6"/>',
    "prev": f'<path {_S} d="M15 5l-7 7 7 7"/>',
    "next": f'<path {_S} d="M9 5l7 7-7 7"/>',
    "reocr": f'<path {_S} d="M20 12a8 8 0 1 1-2.3-5.6"/><path {_A} d="M20 4v5h-5"/>',
    "rotate": f'<path {_S} d="M4 12a8 8 0 0 1 14-5.3"/><path {_A} d="M19 3v4h-4"/><rect {_S} x="8" y="11" width="9" height="9" rx="1"/>',
    "merge": f'<path {_S} d="M6 4v5a5 5 0 0 0 5 5h7"/><path {_S} d="M6 20v-5"/><path {_A} d="M15 11l3 3-3 3"/>',
    "not_dup": f'<circle {_S} cx="9" cy="8" r="3.5"/><path {_S} d="M3 20c0-3.5 2.7-6 6-6s6 2.5 6 6"/><path {_A} d="M16 7l5 5M21 7l-5 5"/>',
    "trash": f'<path {_S} d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/><path {_S} d="M10 11v6M14 11v6"/>',
    # 一覧・出力
    "open": f'<rect {_S} x="3" y="5" width="18" height="14" rx="1.5"/><path {_A} d="M8 12h8M13 9l3 3-3 3"/>',
    "excel": '<rect x="3" y="3" width="18" height="18" rx="2.5" fill="#107C41"/><path d="M8 8l8 8M16 8l-8 8" stroke="#fff" stroke-width="2.2" stroke-linecap="round"/>',
    "outlook": '<rect x="9" y="4" width="12" height="16" rx="1.5" fill="#28A8EA"/><path d="M9 8h12M9 12h12M9 16h12" stroke="#fff" stroke-width="0.8" opacity="0.6"/><rect x="3" y="7" width="10" height="10" rx="1.5" fill="#0F6CBD"/><ellipse cx="8" cy="12" rx="2.4" ry="3" fill="none" stroke="#fff" stroke-width="1.6"/>',
    "qr": f'<rect {_S} x="3" y="3" width="7" height="7" rx="1"/><rect {_S} x="14" y="3" width="7" height="7" rx="1"/><rect {_S} x="3" y="14" width="7" height="7" rx="1"/><rect x="5.5" y="5.5" width="2" height="2" fill="{{c}}"/><rect x="16.5" y="5.5" width="2" height="2" fill="{{c}}"/><rect x="5.5" y="16.5" width="2" height="2" fill="{{c}}"/><path {_A} d="M14 14h3v3M21 14v1M14 20h3M20 18v3"/>',
    "backing": f'<rect x="5" y="3" width="14" height="18" rx="1" fill="#3B3B3B"/><rect x="8" y="7" width="8" height="5" fill="#fff"/><rect x="8" y="14" width="8" height="5" fill="#fff"/>',
    "csv": f'<path {_S} d="M6 3h8l4 4v14H6z"/><path {_S} d="M14 3v4h4"/><path {_A} d="M8.5 12h7M8.5 15h7M8.5 18h4"/>',
    "json": f'<path {_S} d="M9 4c-2 0-2 1.5-2 3s0 3-2 5c2 2 2 3.5 2 5s0 3 2 3M15 4c2 0 2 1.5 2 3s0 3 2 5c-2 2-2 3.5-2 5s0 3-2 3"/>',
    "vcard": f'<rect {_S} x="3" y="5" width="18" height="14" rx="2"/><circle {_A} cx="9" cy="11" r="2"/><path {_A} d="M5.5 16.5c.6-1.6 2-2.5 3.5-2.5s2.9.9 3.5 2.5"/><path {_S} d="M14 10h4M14 13h4"/>',
    "import": f'<path {_S} d="M4 15v5h16v-5"/><path {_A} d="M12 4v11M8 11l4 4 4-4"/>',
    "copy": f'<rect {_S} x="8" y="8" width="12" height="12" rx="1.5"/><path {_S} d="M16 8V4H4v12h4"/>',
    "mail": f'<rect {_S} x="3" y="5" width="18" height="14" rx="1.5"/><path {_A} d="M3.5 6l8.5 7 8.5-7"/>',
    # 表示
    "fit": f'<path {_S} d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>',
    "zoom_in": f'<circle {_S} cx="10.5" cy="10.5" r="6.5"/><path {_S} d="M15.5 15.5L21 21"/><path {_A} d="M10.5 7.5v6M7.5 10.5h6"/>',
    "zoom_out": f'<circle {_S} cx="10.5" cy="10.5" r="6.5"/><path {_S} d="M15.5 15.5L21 21"/><path {_A} d="M7.5 10.5h6"/>',
    "collapse": f'<path {_S} d="M6 15l6-6 6 6"/>',
    "expand": f'<path {_S} d="M6 9l6 6 6-6"/>',
    "panel": f'<rect {_S} x="3" y="4" width="18" height="16" rx="1.5"/><path {_A} d="M9 4v16"/>',
    # 設定・その他
    "settings": f'<circle {_A} cx="12" cy="12" r="3"/><path {_S} d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1"/>',
    "dictionary": f'<path {_S} d="M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z"/><path {_S} d="M5 17a3 3 0 0 1 3-3h11"/><path {_A} d="M9 8h6"/>',
    "folder_open": f'<path {_S} d="M3 6h6l2 2h9v3"/><path {_S} d="M3 6v13h15l3-8H7l-3 8"/>',
    "help": f'<circle {_S} cx="12" cy="12" r="9"/><path {_A} d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.3-1 .9-1 1.7v.5"/><circle cx="12" cy="17" r="1" fill="{{a}}"/>',
    "info": f'<circle {_S} cx="12" cy="12" r="9"/><path {_A} d="M12 11v6"/><circle cx="12" cy="7.8" r="1" fill="{{a}}"/>',
    "search": f'<circle {_S} cx="10.5" cy="10.5" r="6.5"/><path {_S} d="M15.5 15.5L21 21"/>',
    "filter": f'<path {_S} d="M4 5h16l-6 7v6l-4 2v-8z"/>',
    "back": f'<circle {_S} cx="12" cy="12" r="9"/><path {_S} d="M13 8l-4 4 4 4"/>',
    "exit": f'<path {_S} d="M14 4h6v16h-6"/><path {_A} d="M15 12H4M8 8l-4 4 4 4"/>',
    # ナビ（左のモジュール切替）
    "nav_import": f'<rect {_S} x="4" y="3" width="16" height="18" rx="1.5"/><rect {_A} x="7" y="6" width="10" height="5"/><rect {_A} x="7" y="13" width="10" height="5"/>',
    "nav_review": f'<rect {_S} x="3" y="5" width="18" height="14" rx="2"/><circle {_S} cx="8.5" cy="11" r="2"/><path {_S} d="M5.5 16c.6-1.4 1.7-2 3-2s2.4.6 3 2"/><path {_A} d="M14 10h4M14 13.5h3"/>',
    "nav_list": f'<rect {_S} x="3" y="4" width="18" height="16" rx="1.5"/><path {_S} d="M3 9h18M3 14h18M9 4v16"/>',
}


@lru_cache(maxsize=512)
def _pixmap(name: str, size: int, color: str, accent: str, dpr: float) -> QPixmap:
    body = ICONS[name].replace("{c}", color).replace("{a}", accent)
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    px = int(size * dpr)
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r.render(p, QRectF(0, 0, px, px))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name: str, color: str = LINE, accent: str = ACCENT) -> QIcon:
    """複数サイズ・無効状態（灰色）入りの QIcon を返す。"""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    dpr = app.devicePixelRatio() if app else 1.0
    ic = QIcon()
    for s in (16, 20, 24, 32, 40):
        ic.addPixmap(_pixmap(name, s, color, accent, dpr), QIcon.Mode.Normal)
        ic.addPixmap(_pixmap(name, s, "#B8B8B8", "#B8B8B8", dpr), QIcon.Mode.Disabled)
    return ic
