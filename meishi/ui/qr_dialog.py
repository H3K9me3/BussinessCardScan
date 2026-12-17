"""［iPhoneに追加（QRコード）］ダイアログ。

名刺の連絡先をQRコードで表示し、iPhoneの標準カメラで読み取って「連絡先に追加」する。
複数選んだ場合は ←/→ で1件ずつ切り替える。表示するだけで、ファイル保存・送信はしない。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap, QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton

from ..models import CardRecord, REVIEW_CONFIRMED
from ..qr import vcard_qr_png, QrTooLong
from .icons import icon


class QrDialog(QDialog):
    def __init__(self, parent, records: list[CardRecord], start: int = 0):
        super().__init__(parent)
        self.records = records
        self.i = max(0, min(start, len(records) - 1))
        self.setWindowTitle("iPhoneに追加（QRコード）")
        self.setMinimumSize(460, 640)
        self.setStyleSheet("QDialog { background: white; }")

        self.name = QLabel()
        self.name.setStyleSheet("font-size:17pt; font-weight:300;")
        self.name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sub = QLabel()
        self.sub.setObjectName("PaneSub")
        self.sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sub.setWordWrap(True)
        self.badge = QLabel()
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr = QLabel()
        self.qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr.setMinimumSize(380, 380)
        how = QLabel("iPhoneの［カメラ］をQRコードに向ける → 表示された通知をタップ →"
                     "［新規連絡先を作成］（既にいる人なら［既存の連絡先に追加］）")
        how.setWordWrap(True)
        how.setObjectName("MessageBarInfo")
        how.setContentsMargins(10, 6, 10, 6)
        caution = QLabel("QRコードには連絡先の内容がそのまま入っています。周囲の人に読み取られないよう注意してください。")
        caution.setWordWrap(True)
        caution.setObjectName("PaneSub")

        self.prev = QPushButton(icon("prev"), " 前へ")
        self.next = QPushButton("次へ ")
        self.next.setIcon(icon("next"))
        self.next.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.prev.clicked.connect(lambda: self.step(-1))
        self.next.clicked.connect(lambda: self.step(1))
        self.pos = QLabel()
        self.pos.setAlignment(Qt.AlignmentFlag.AlignCenter)
        close = QPushButton("閉じる")
        close.setObjectName("Primary")
        close.clicked.connect(self.accept)
        nav = QHBoxLayout()
        nav.addWidget(self.prev)
        nav.addWidget(self.pos, 1)
        nav.addWidget(self.next)
        nav.addSpacing(16)
        nav.addWidget(close)

        v = QVBoxLayout(self)
        v.setContentsMargins(20, 16, 20, 14)
        v.addWidget(self.name)
        v.addWidget(self.sub)
        v.addWidget(self.badge)
        v.addWidget(self.qr, 1)
        v.addWidget(how)
        v.addWidget(caution)
        v.addLayout(nav)
        QShortcut(QKeySequence(Qt.Key.Key_Left), self, activated=lambda: self.step(-1))
        QShortcut(QKeySequence(Qt.Key.Key_Right), self, activated=lambda: self.step(1))
        self.show_current()

    def step(self, d: int):
        j = self.i + d
        if 0 <= j < len(self.records):
            self.i = j
            self.show_current()

    def show_current(self):
        r = self.records[self.i]
        self.name.setText(r.get("name") or r.get("name_en") or "（氏名なし）")
        self.sub.setText(" ／ ".join(x for x in (r.get("company"), r.get("department"), r.get("title")) if x))
        if r.review_status == REVIEW_CONFIRMED:
            self.badge.setText("<span style='color:#107C10'>✔ 確認済み</span>")
        else:
            self.badge.setText("<span style='background:#FFF4CE'>&nbsp;⚠ 未確認：先に確認画面で内容を確かめることをおすすめします&nbsp;</span>")
        try:
            pm = QPixmap()
            pm.loadFromData(vcard_qr_png(r, scale=8))
            self.qr.setPixmap(pm.scaled(400, 400, Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.FastTransformation))  # 拡大でもドットをぼかさない
        except QrTooLong:
            self.qr.setText("内容が長すぎてQRコードに入りません。\n住所やメモを短くしてください。")
        self.pos.setText(f"{self.i + 1} / {len(self.records)}")
        self.prev.setEnabled(self.i > 0)
        self.next.setEnabled(self.i < len(self.records) - 1)
