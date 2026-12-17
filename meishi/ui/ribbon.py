"""Office風リボン（タブ＋グループ＋大小ボタン）とタイトル帯・左ナビ。

使い方:
    rb = Ribbon()
    page = rb.add_tab("review", "確認")
    g = page.add_group("確認")
    g.add_large(action)                 # 大ボタン（アイコン32px＋下に文字）
    g.add_smalls([a1, a2, a3])          # 小ボタン3段
    g.add_widget(combo, "表示")          # コンボボックス等
ボタンは QAction を共有するので、有効/無効・チェック状態は自動で全ボタンに反映される。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QToolButton, QLabel,
                               QStackedWidget, QFrame, QSizePolicy, QPushButton, QButtonGroup)

from .icons import icon


def make_action(parent, text: str, icon_name: str | None, slot=None, shortcut: str | None = None,
                tip: str = "", icon_text: str | None = None, checkable: bool = False) -> QAction:
    """text: メニュー・ツールチップ用の名前 / icon_text: 大ボタンの表示（\\n で2行）"""
    a = QAction(text, parent)
    if icon_name:
        a.setIcon(icon(icon_name))
    if icon_text:
        a.setIconText(icon_text)
    if shortcut:
        a.setShortcut(QKeySequence(shortcut))
        a.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
    tt = f"<b>{text}</b>" + (f" ({QKeySequence(shortcut).toString(QKeySequence.SequenceFormat.NativeText)})" if shortcut else "")
    if tip:
        tt += f"<br>{tip}"
    a.setToolTip(tt)
    a.setCheckable(checkable)
    if slot is not None:
        (a.toggled if checkable else a.triggered).connect(slot)
    return a


class RibbonGroup(QWidget):
    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("RibbonGroup")
        v = QVBoxLayout(self)
        v.setContentsMargins(4, 2, 4, 2)
        v.setSpacing(0)
        self.row = QHBoxLayout()
        self.row.setSpacing(2)
        self.row.setContentsMargins(0, 0, 0, 0)
        v.addLayout(self.row, 1)
        t = QLabel(title)
        t.setObjectName("RibbonGroupTitle")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(t)

    def add_large(self, action: QAction) -> QToolButton:
        b = QToolButton()
        b.setObjectName("RibbonLarge")
        b.setDefaultAction(action)
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        b.setIconSize(QSize(32, 32))
        b.setMinimumWidth(50)
        b.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self.row.addWidget(b)
        return b

    def add_smalls(self, actions: list[QAction]) -> list[QToolButton]:
        col = QVBoxLayout()
        col.setSpacing(0)
        col.setContentsMargins(0, 0, 0, 0)
        btns = []
        for a in actions:
            b = QToolButton()
            b.setObjectName("RibbonSmall")
            b.setDefaultAction(a)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setIconSize(QSize(16, 16))
            b.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            # 小ボタンは常に1行の名前（大ボタン用の2行表記 iconText を使わない）
            fix = (lambda btn=b, act=a: btn.setText(act.text()))
            fix()
            a.changed.connect(fix)
            col.addWidget(b)
            btns.append(b)
        col.addStretch()
        self.row.addLayout(col)
        return btns

    def add_widget(self, w: QWidget, label: str | None = None) -> None:
        col = QVBoxLayout()
        col.setSpacing(2)
        col.setContentsMargins(2, 4, 2, 0)
        if label:
            col.addWidget(QLabel(label))
        col.addWidget(w)
        col.addStretch()
        self.row.addLayout(col)


class RibbonPage(QWidget):
    def __init__(self):
        super().__init__()
        self.h = QHBoxLayout(self)
        self.h.setContentsMargins(4, 2, 4, 2)
        self.h.setSpacing(0)
        self.h.addStretch()

    def add_group(self, title: str) -> RibbonGroup:
        g = RibbonGroup(title)
        idx = self.h.count() - 1
        if idx > 0:
            sep = QFrame()
            sep.setObjectName("RibbonSep")
            sep.setFixedWidth(1)
            self.h.insertWidget(idx, sep)
            idx += 1
        self.h.insertWidget(idx, g)
        return g


class Ribbon(QWidget):
    currentChanged = Signal(str)
    fileClicked = Signal()

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        row = QWidget()
        row.setObjectName("RibbonTabRow")
        self.tab_row = QHBoxLayout(row)
        self.tab_row.setContentsMargins(0, 0, 4, 0)
        self.tab_row.setSpacing(0)
        fb = QPushButton("ファイル")
        fb.setObjectName("FileButton")
        fb.clicked.connect(self.fileClicked)
        self.tab_row.addWidget(fb)
        self.tab_row.addSpacing(4)
        self.tab_row.addStretch()
        self.btn_collapse = QToolButton()
        self.btn_collapse.setObjectName("RibbonTab")
        self.btn_collapse.setIcon(icon("collapse"))
        self.btn_collapse.setToolTip("リボンを折りたたむ／固定する (Ctrl+F1)")
        self.btn_collapse.clicked.connect(self.toggle_collapsed)
        self.tab_row.addWidget(self.btn_collapse)
        v.addWidget(row)
        self.body = QStackedWidget()
        self.body.setObjectName("RibbonBody")
        self.body.setFixedHeight(96)
        v.addWidget(self.body)
        self._tabs: dict[str, tuple[QToolButton, RibbonPage]] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._collapsed = False
        self._current = ""

    def add_tab(self, key: str, title: str) -> RibbonPage:
        b = QToolButton()
        b.setObjectName("RibbonTab")
        b.setText(title)
        b.setCheckable(True)
        b.clicked.connect(lambda: self.set_current(key, user=True))
        self._group.addButton(b)
        self.tab_row.insertWidget(self.tab_row.count() - 2, b)
        page = RibbonPage()
        self.body.addWidget(page)
        self._tabs[key] = (b, page)
        if len(self._tabs) == 1:
            self.set_current(key)
        return page

    def page(self, key: str) -> RibbonPage:
        return self._tabs[key][1]

    def current(self) -> str:
        return self._current

    def set_current(self, key: str, user: bool = False):
        b, page = self._tabs[key]
        b.setChecked(True)
        self.body.setCurrentWidget(page)
        if self._collapsed and user:
            self.set_collapsed(False)
        if key != self._current:
            self._current = key
            self.currentChanged.emit(key)

    def set_collapsed(self, on: bool):
        self._collapsed = on
        self.body.setVisible(not on)
        self.btn_collapse.setIcon(icon("expand" if on else "collapse"))

    def toggle_collapsed(self):
        self.set_collapsed(not self._collapsed)


class NavRail(QWidget):
    """左端のモジュール切替（Outlookのメール／予定表…に相当）。"""
    changed = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("NavRail")
        self.setFixedWidth(68)
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(0, 6, 0, 6)
        self.v.setSpacing(2)
        self.v.addStretch()
        self._btns: dict[str, QToolButton] = {}
        self._grp = QButtonGroup(self)

    def add(self, key: str, text: str, icon_name: str, shortcut: str | None = None):
        b = QToolButton()
        b.setObjectName("NavButton")
        b.setText(text)
        b.setIcon(icon(icon_name))
        b.setIconSize(QSize(26, 26))
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        b.setCheckable(True)
        b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        if shortcut:
            b.setShortcut(QKeySequence(shortcut))
            b.setToolTip(f"{text} ({shortcut})")
        b.clicked.connect(lambda: self.changed.emit(key))
        self._grp.addButton(b)
        self.v.insertWidget(self.v.count() - 1, b)
        self._btns[key] = b

    def set_current(self, key: str):
        if key in self._btns:
            self._btns[key].setChecked(True)

    def set_text(self, key: str, text: str):
        self._btns[key].setText(text)
