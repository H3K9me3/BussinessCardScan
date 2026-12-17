"""画像表示ビュー（ズーム・パン・名刺枠の編集・項目位置のハイライト）。

座標系: シーン座標 = 画像のピクセル座標（画像を (0,0) に置く）。
"""
from __future__ import annotations

import numpy as np
import cv2
from PySide6.QtCore import Qt, QPointF, QRectF, Signal
from PySide6.QtGui import QImage, QPixmap, QPen, QBrush, QColor, QPolygonF, QPainter, QFont
from PySide6.QtWidgets import (QGraphicsView, QGraphicsScene, QGraphicsPixmapItem,
                               QGraphicsPolygonItem, QGraphicsEllipseItem, QGraphicsItem,
                               QGraphicsRectItem, QGraphicsSimpleTextItem)


def np_to_pixmap(img: np.ndarray) -> QPixmap:
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    h, w = rgb.shape[:2]
    qimg = QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(qimg)


class _Handle(QGraphicsEllipseItem):
    def __init__(self, parent: "QuadItem", idx: int, r: float):
        super().__init__(-r, -r, 2 * r, 2 * r, parent)
        self.idx = idx
        self.setBrush(QBrush(QColor(255, 80, 0)))
        self.setPen(QPen(Qt.GlobalColor.white, r * 0.25))
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setZValue(2)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged and self.parentItem():
            self.parentItem().handle_moved(self.idx, self.pos())
        return super().itemChange(change, value)


class QuadItem(QGraphicsPolygonItem):
    """名刺の切り出し枠。全体をドラッグで移動、角の丸をドラッグで変形、Deleteで削除。"""

    def __init__(self, pts: np.ndarray, number: int, scale_hint: float):
        super().__init__()
        self._pts = [QPointF(float(x), float(y)) for x, y in pts]
        self.setPolygon(QPolygonF(self._pts))
        w = max(2.0, 3 * scale_hint)
        self.setPen(QPen(QColor(230, 30, 30), w))
        self.setBrush(QBrush(QColor(230, 30, 30, 30)))
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        self._updating = True
        self.label = QGraphicsSimpleTextItem(str(number), self)
        self._handles = [_Handle(self, i, 9 * scale_hint) for i in range(4)]
        for h, p in zip(self._handles, self._pts):
            h.setPos(p)
        self._updating = False
        f = QFont()
        f.setPointSizeF(28 * scale_hint)
        f.setBold(True)
        self.label.setFont(f)
        self.label.setBrush(QBrush(QColor(230, 30, 30)))
        self._place_label()

    def _place_label(self):
        c = self.polygon().boundingRect().center()
        r = self.label.boundingRect()
        self.label.setPos(c.x() - r.width() / 2, c.y() - r.height() / 2)

    def handle_moved(self, idx: int, pos: QPointF):
        if self._updating:
            return
        self._pts[idx] = pos
        self.setPolygon(QPolygonF(self._pts))
        self._place_label()

    def set_number(self, n: int):
        self.label.setText(str(n))
        self._place_label()

    def points(self) -> np.ndarray:
        off = self.pos()
        return np.array([[p.x() + off.x(), p.y() + off.y()] for p in self._pts], dtype=np.float32)

    def paint(self, painter, option, widget=None):
        if self.isSelected():
            self.setBrush(QBrush(QColor(255, 140, 0, 60)))
        else:
            self.setBrush(QBrush(QColor(230, 30, 30, 30)))
        super().paint(painter, option, widget)


class ImageView(QGraphicsView):
    quadsChanged = Signal()
    zoomChanged = Signal(int)
    clickedAt = Signal(float, float)   # 枠追加モードでクリック（ドラッグでない）した画像上の座標      # 表示倍率（%）。ステータスバーのズームスライダーと連動

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(QBrush(QColor(232, 232, 232)))   # Officeの作業領域と同じ淡いグレー
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self._pix: QGraphicsPixmapItem | None = None
        self._quads: list[QuadItem] = []
        self._hl: QGraphicsRectItem | None = None
        self._add_mode = False
        self._rubber_start: QPointF | None = None
        self._rubber: QGraphicsRectItem | None = None
        self._img_size = (1, 1)

    # ---------- 画像 ----------
    def set_image(self, img: np.ndarray | None):
        self.scene().clear()
        self._quads, self._hl, self._pix = [], None, None
        if img is None:
            return
        self._pix = self.scene().addPixmap(np_to_pixmap(img))
        self._img_size = (img.shape[1], img.shape[0])
        self.scene().setSceneRect(QRectF(0, 0, img.shape[1], img.shape[0]))
        self.fit()

    def fit(self):
        if self._pix:
            self.fitInView(self._pix, Qt.AspectRatioMode.KeepAspectRatio)
            self.zoomChanged.emit(self.zoom_percent())

    def zoom_percent(self) -> int:
        return int(round(self.transform().m11() * 100))

    def set_zoom_percent(self, pct: int):
        pct = max(5, min(800, int(pct)))
        cur = self.transform().m11() or 1.0
        f = (pct / 100) / cur
        if abs(f - 1) > 0.001:
            self.scale(f, f)
            self.zoomChanged.emit(self.zoom_percent())

    def zoom_by(self, factor: float):
        self.set_zoom_percent(self.zoom_percent() * factor)

    def wheelEvent(self, e):
        self.zoom_by(1.2 if e.angleDelta().y() > 0 else 1 / 1.2)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._pix and not self._quads and self._hl is None:
            self.fit()

    # ---------- ハイライト（確認画面で項目の位置を示す） ----------
    def highlight(self, bbox):
        if self._hl is not None:
            self.scene().removeItem(self._hl)
            self._hl = None
        if not bbox or not self._pix:
            return
        x, y, w, h = bbox
        pad = max(4, h * 0.15)
        self._hl = self.scene().addRect(QRectF(x - pad, y - pad, w + 2 * pad, h + 2 * pad),
                                        QPen(QColor(255, 120, 0), max(2, h * 0.08)),
                                        QBrush(QColor(255, 200, 0, 50)))
        self.ensureVisible(self._hl, 40, 40)

    # ---------- 名刺枠の編集 ----------
    def _scale_hint(self) -> float:
        return max(self._img_size) / 1500

    def set_quads(self, quads: list[np.ndarray]):
        for q in self._quads:
            self.scene().removeItem(q)
        self._quads = []
        for i, q in enumerate(quads, start=1):
            self._add_quad_item(q, i)

    def _add_quad_item(self, pts, n):
        item = QuadItem(pts, n, self._scale_hint())
        self.scene().addItem(item)
        self._quads.append(item)

    def add_quad(self, pts: np.ndarray):
        self._add_quad_item(pts, len(self._quads) + 1)
        self.quadsChanged.emit()

    def quads(self) -> list[np.ndarray]:
        return [q.points() for q in self._quads]

    def delete_selected(self) -> int:
        sel = [q for q in self._quads if q.isSelected()]
        for q in sel:
            self.scene().removeItem(q)
            self._quads.remove(q)
        for i, q in enumerate(self._quads, start=1):
            q.set_number(i)
        if sel:
            self.quadsChanged.emit()
        return len(sel)

    def set_add_mode(self, on: bool):
        self._add_mode = on
        self.setDragMode(QGraphicsView.DragMode.NoDrag if on else QGraphicsView.DragMode.ScrollHandDrag)
        self.viewport().setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.OpenHandCursor)

    def mousePressEvent(self, e):
        if self._add_mode and e.button() == Qt.MouseButton.LeftButton and self._pix:
            self._rubber_start = self.mapToScene(e.position().toPoint())
            self._rubber = self.scene().addRect(QRectF(self._rubber_start, self._rubber_start),
                                                QPen(QColor(0, 160, 255), 3 * self._scale_hint()))
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._rubber is not None:
            p = self.mapToScene(e.position().toPoint())
            self._rubber.setRect(QRectF(self._rubber_start, p).normalized())
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._rubber is not None:
            r = self._rubber.rect()
            self.scene().removeItem(self._rubber)
            self._rubber = None
            if r.width() > 30 and r.height() > 30:
                pts = np.array([[r.left(), r.top()], [r.right(), r.top()],
                                [r.right(), r.bottom()], [r.left(), r.bottom()]], dtype=np.float32)
                self._add_quad_item(pts, len(self._quads) + 1)
                self.quadsChanged.emit()
            else:
                self.clickedAt.emit(self._rubber_start.x(), self._rubber_start.y())
            return
        super().mouseReleaseEvent(e)
        if self._quads:
            self.quadsChanged.emit()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_selected()
            return
        super().keyPressEvent(e)
