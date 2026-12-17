"""一覧タブ: データベースの検索・閲覧・出力。"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QLineEdit, QComboBox,
                               QPushButton, QTableWidget, QTableWidgetItem, QLabel, QSplitter,
                               QFileDialog, QMessageBox, QAbstractItemView, QHeaderView, QMenu)

from ..export import export_excel, export_csv, export_json, export_vcard, import_json, STATUS_JA
from .icons import icon
from .ribbon import make_action
from ..models import FIELD_KEYS, FIELD_LABELS, EXTRA_LABELS, REVIEW_PENDING, REVIEW_CONFIRMED

COLUMNS = ["id", "review_status", "company", "department", "title", "name", "name_kana",
           "email", "tel", "mobile", "fax", "zip", "address", "url", "corporate_number",
           "exchanged_on", "tags", "note"]
HEADERS = {"id": "ID", "review_status": "状態", **FIELD_LABELS, **EXTRA_LABELS}


class _NumItem(QTableWidgetItem):
    def __lt__(self, other):
        try:
            return int(self.text()) < int(other.text())
        except ValueError:
            return super().__lt__(other)


class ListTab(QWidget):
    openRequested = Signal(int)
    dataChanged = Signal()

    def __init__(self, main):
        super().__init__()
        self.main = main
        self._records = []

        self.search = QLineEdit()
        self.search.setPlaceholderText("検索（会社名・氏名・メール・住所・タグ… スペース区切りでAND）")
        self.search.setClearButtonEnabled(True)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.reload)
        self.search.textChanged.connect(lambda: self._timer.start())
        self.status = QComboBox()
        self.status.addItems(["すべて", "未確認", "確認済"])
        self.status.currentIndexChanged.connect(self.reload)
        self.status.setMinimumWidth(90)
        self.count = QLabel()
        self.count.setObjectName("PaneSub")
        sicon = QLabel()
        sicon.setPixmap(icon("search").pixmap(18, 18))
        top = QHBoxLayout()
        top.addWidget(sicon)
        top.addWidget(self.search, 1)
        top.addWidget(self.count)

        self.table = QTableWidget()
        self.table.setColumnCount(len(COLUMNS))
        self.table.setHorizontalHeaderLabels([HEADERS[c] for c in COLUMNS])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(True)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.doubleClicked.connect(self._open_current)
        self.table.itemSelectionChanged.connect(lambda: (self._preview(), self.update_actions()))
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setShowGrid(True)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)

        self.preview = QLabel("名刺を選択するとここに表示されます")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setObjectName("PaneSub")
        self.preview.setMinimumWidth(320)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop)
        rv = QVBoxLayout()
        rv.setContentsMargins(10, 8, 10, 8)
        rv.addWidget(self.preview)
        rv.addWidget(self.detail, 1)
        self.preview_pane = QWidget()
        self.preview_pane.setLayout(rv)

        split = QSplitter()
        split.addWidget(self.table)
        split.addWidget(self.preview_pane)
        split.setSizes([1000, 360])

        self._build_actions()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 0)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        self.update_actions()

    # ---------- 操作（リボンに並ぶ） ----------
    def _build_actions(self):
        A = make_action
        self.actions = {
            "open": A(self, "開いて編集", "open", self._open_current, "Return",
                      "選択した名刺を確認画面で開きます", "開いて\n編集"),
            "delete": A(self, "削除", "trash", self.delete_selected, "Delete", "選択した名刺を削除します（画像も削除）"),
            "copy_email": A(self, "メールアドレスをコピー", "mail", lambda: self._copy("email"), None,
                            "選択した人のメールアドレスを ; 区切りでコピー（Outlookの宛先に貼り付け可）"),
            "excel": A(self, "Excelに出力", "excel", self.export_excel, "Ctrl+E",
                       "選択行（未選択なら表示中の全件）を .xlsx に出力。要確認セルは色付き", "Excel"),
            "outlook": A(self, "Outlook取り込み用CSV", "outlook", self.export_outlook_csv, None,
                         "選択行（未選択なら表示中の全件）を、Outlookの［連絡先のインポート］で取り込めるCSVに出力します",
                         "Outlook\n用CSV"),
            "iphone": A(self, "iPhoneに追加（QRコード）", "qr", self.show_qr, None,
                        "選択した名刺をQRコードで1件ずつ表示。iPhoneのカメラで読み取って連絡先に追加します",
                        "iPhone\nに追加"),
            "csv": A(self, "CSVに出力", "csv", self.export_csv),
            "json": A(self, "JSONに出力", "json", self.export_json, None, "補正履歴も含めて出力（バックアップ・移行用）"),
            "vcard": A(self, "vCard(.vcf)に出力", "vcard", self.export_vcard, None,
                       "Outlook・スマホの連絡先に取り込める形式", "Outlook\n連絡先"),
            "import_json": A(self, "JSONを取り込む", "import", self.import_json),
            "preview": A(self, "閲覧ウィンドウ", "panel", lambda on: self.preview_pane.setVisible(on), None,
                         "右側の名刺プレビューを表示／非表示", checkable=True),
        }
        self.actions["preview"].setChecked(True)
        for k in ("open", "delete"):   # 表にフォーカスがあるときだけ効くキー
            self.actions[k].setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            self.table.addAction(self.actions[k])

    def update_actions(self):
        sel = bool(self._selected_ids())
        for k in ("open", "delete", "copy_email", "iphone"):
            self.actions[k].setEnabled(sel)
        has = bool(self._records)
        for k in ("excel", "csv", "json", "vcard", "outlook"):
            self.actions[k].setEnabled(has)

    # ---------- 表示 ----------
    def reload(self):
        st = {0: None, 1: REVIEW_PENDING, 2: REVIEW_CONFIRMED}[self.status.currentIndex()]
        self._records = self.main.db.list(self.search.text(), st)
        thr = self.main.cfg.review_threshold
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(self._records))
        for r_i, rec in enumerate(self._records):
            flat = rec.flat()
            for c_i, col in enumerate(COLUMNS):
                if col == "id":
                    it = _NumItem(str(rec.id))
                elif col == "review_status":
                    it = QTableWidgetItem(STATUS_JA.get(rec.review_status, rec.review_status))
                else:
                    it = QTableWidgetItem(flat.get(col, ""))
                    if col in rec.fields and rec.review_status == REVIEW_PENDING \
                            and rec.fields[col].needs_review(thr):
                        it.setBackground(QColor("#FFF2CC"))
                        it.setToolTip("\n".join(rec.fields[col].messages))
                it.setData(Qt.ItemDataRole.UserRole, rec.id)
                self.table.setItem(r_i, c_i, it)
        self.table.setSortingEnabled(True)
        if self._records and self.table.columnWidth(2) < 120:
            self.table.resizeColumnsToContents()
            for c in range(self.table.columnCount()):
                self.table.setColumnWidth(c, min(self.table.columnWidth(c), 260))
        total = self.main.db.count()
        self.count.setText(f"{len(self._records)} 件 / 全 {total} 件")
        self.update_actions()

    def _selected_ids(self) -> list[int]:
        rows = sorted({i.row() for i in self.table.selectedItems()})
        return [self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in rows]

    def _target_records(self):
        ids = self._selected_ids()
        if len(ids) > 1:
            return [self.main.db.get(i) for i in ids]
        return self._records

    def _preview(self):
        ids = self._selected_ids()
        if not ids:
            return
        rec = self.main.db.get(ids[0])
        if not rec:
            return
        p = self.main.cfg.images_dir() / rec.image_path if rec.image_path else None
        if p and p.exists():
            pm = QPixmap(str(p))
            self.preview.setPixmap(pm.scaledToWidth(min(420, max(300, self.preview.width())),
                                                    Qt.TransformationMode.SmoothTransformation))
        else:
            self.preview.setText("（画像なし）")
        lines = [f"<b>{FIELD_LABELS[k]}</b>: {rec.get(k)}" for k in FIELD_KEYS if rec.get(k)]
        lines += [f"<b>{EXTRA_LABELS[k]}</b>: {v}" for k, v in rec.extras.items() if v]
        for h in reversed(rec.history[-3:]):
            ch = "、".join(f"{FIELD_LABELS.get(c['field'], c['field'])} {c['old'] or '（空）'}→{c['new']}"
                          for c in h.get("changes", [])) or "交換日・画像を更新"
            lines.append(f"<span style='color:#616161'>更新 {h.get('date', '')[:10]}: {ch}</span>")
        self.detail.setText("<br>".join(lines))

    def _open_current(self):
        ids = self._selected_ids()
        if ids:
            self.openRequested.emit(ids[0])

    def _menu(self, pos):
        m = QMenu(self)
        for k in ("open", "copy_email", "iphone", None, "excel", "outlook", None, "delete"):
            m.addSeparator() if k is None else m.addAction(self.actions[k])
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _copy(self, key):
        from PySide6.QtWidgets import QApplication
        vals = [self.main.db.get(i).get(key) for i in self._selected_ids()]
        QApplication.clipboard().setText("; ".join(v for v in vals if v))

    def delete_selected(self):
        ids = self._selected_ids()
        if not ids:
            return
        if QMessageBox.question(self, "削除", f"{len(ids)} 件を削除しますか？（名刺画像も削除）") \
                != QMessageBox.StandardButton.Yes:
            return
        for i in ids:
            self.main.db.delete(i)
        self.dataChanged.emit()
        self.reload()

    # ---------- 出力 ----------
    def _save_path(self, title, ext, filt) -> Path | None:
        name = f"名刺一覧_{dt.date.today():%Y%m%d}{ext}"
        start = str(Path(self.main.cfg.last_open_dir or Path.home()) / name)
        p, _ = QFileDialog.getSaveFileName(self, title, start, filt)
        return Path(p) if p else None

    def _done(self, path, n):
        QMessageBox.information(self, "出力", f"{n} 件を出力しました。\n{path}")

    def export_excel(self):
        recs = self._target_records()
        p = self._save_path("Excelに出力", ".xlsx", "Excel (*.xlsx)")
        if p:
            thr = self.main.cfg.review_threshold if self.main.cfg.excel_highlight_review else None
            export_excel(recs, p, thr)
            self._done(p, len(recs))

    def export_csv(self):
        recs = self._target_records()
        p = self._save_path("CSVに出力", ".csv", "CSV (*.csv)")
        if p:
            export_csv(recs, p)
            self._done(p, len(recs))

    def export_json(self):
        recs = self._target_records()
        p = self._save_path("JSONに出力", ".json", "JSON (*.json)")
        if p:
            export_json(recs, p)
            self._done(p, len(recs))

    def export_vcard(self):
        recs = self._target_records()
        p = self._save_path("vCardに出力", ".vcf", "vCard (*.vcf)")
        if p:
            export_vcard(recs, p)
            self._done(p, len(recs))

    def export_outlook_csv(self):
        from ..outlook import export_outlook_csv
        recs = self._target_records()
        pending = [r for r in recs if r.review_status != REVIEW_CONFIRMED]
        if pending:
            ans = QMessageBox.question(
                self, "Outlook用CSV",
                f"未確認の名刺が {len(pending)} 件含まれています。\n"
                "OCRの読み間違いをOutlookに持ち込まないよう、確認済みの名刺だけを出力しますか？\n\n"
                "［はい］確認済みのみ　［いいえ］すべて出力",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel)
            if ans == QMessageBox.StandardButton.Cancel:
                return
            if ans == QMessageBox.StandardButton.Yes:
                recs = [r for r in recs if r.review_status == REVIEW_CONFIRMED]
        if not recs:
            QMessageBox.information(self, "Outlook用CSV", "出力する名刺がありません。")
            return
        p = self._save_path("Outlook取り込み用CSV", "_Outlook取込.csv", "CSV (*.csv)")
        if not p:
            return
        export_outlook_csv(recs, p)
        QMessageBox.information(
            self, "Outlook用CSV",
            f"{len(recs)} 件を出力しました。\n{p}\n\n"
            "【取り込み方】\n"
            "■ 新しいOutlook／Web版：［連絡先］→［連絡先を管理］→［連絡先のインポート］でこのCSVを選択\n"
            "■ クラシック版：［ファイル］→［開く/エクスポート］→［インポート/エクスポート］→\n"
            "　［他のプログラムまたはファイルからのインポート］→［テキスト ファイル (カンマ区切り)］→\n"
            "　取り込み先の連絡先フォルダーを選択。列の対応が自動で付かない項目は［フィールドの一致］で指定\n\n"
            "※ 取り込みは Outlook 側の操作です。まず数件で試してから全件を取り込むと安心です。")

    def show_qr(self):
        ids = self._selected_ids()
        if not ids:
            return
        from .qr_dialog import QrDialog
        QrDialog(self, [self.main.db.get(i) for i in ids]).exec()

    def import_json(self):
        p, _ = QFileDialog.getOpenFileName(self, "JSONを取り込む", "", "JSON (*.json)")
        if not p:
            return
        try:
            recs = import_json(Path(p))
        except Exception as e:
            QMessageBox.warning(self, "取込エラー", str(e))
            return
        for r in recs:
            r.image_path = r.image_path if (self.main.cfg.images_dir() / r.image_path).exists() else ""
            self.main.db.insert(r)
        self.dataChanged.emit()
        self.reload()
        QMessageBox.information(self, "取込", f"{len(recs)} 件を取り込みました。")
