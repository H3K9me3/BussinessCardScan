"""確認タブ: 名刺画像と抽出結果を並べて確認・修正する。

色の意味（項目の背景色）:
  緑=辞書や他項目で裏付けあり / 青=自動補正した / 黄=要確認 / 赤=書式エラー / 白=書式OK
入力欄にカーソルを置くと、名刺画像上でその文字の位置がハイライトされる。
プルダウンには補正前の値や辞書の候補が入っている。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QEvent, Signal
from PySide6.QtGui import QKeySequence, QColor
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QFormLayout, QComboBox,
                               QLineEdit, QPlainTextEdit, QPushButton, QListWidget, QListWidgetItem,
                               QLabel, QSplitter, QScrollArea, QMessageBox, QFrame)

from ..db import mark_confirmed
from ..imaging import imread, imwrite, rotate90
from ..models import (FIELD_KEYS, FIELD_LABELS, EXTRA_KEYS, EXTRA_LABELS, REVIEW_PENDING,
                      REVIEW_CONFIRMED, STATUS_MANUAL, STATUS_EMPTY, STATUS_VERIFIED,
                      STATUS_CORRECTED, STATUS_WARNING, STATUS_ERROR, CardRecord)
from .image_view import ImageView
from .icons import icon
from .ribbon import make_action
from .workers import FuncWorker

STATUS_COLORS = {
    STATUS_VERIFIED: "#E2F0D9", STATUS_CORRECTED: "#DDEBF7", STATUS_WARNING: "#FFF2CC",
    STATUS_ERROR: "#F8CBAD", STATUS_MANUAL: "#FFFFFF", STATUS_EMPTY: "#FFFFFF", "ok": "#FFFFFF",
}
STATUS_TEXT = {
    STATUS_VERIFIED: "照合OK", STATUS_CORRECTED: "自動補正", STATUS_WARNING: "要確認",
    STATUS_ERROR: "エラー", STATUS_MANUAL: "確認済", STATUS_EMPTY: "", "ok": "",
}


class FieldEditor(QWidget):
    focused = Signal(str)

    def __init__(self, key: str):
        super().__init__()
        self.key = key
        self.combo = QComboBox()
        self.combo.setEditable(True)
        self.combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.combo.setMinimumWidth(220)
        self.combo.lineEdit().installEventFilter(self)
        self.badge = QLabel()
        self.badge.setFixedWidth(58)
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.combo, 1)
        lay.addWidget(self.badge)
        self._orig = ""

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.FocusIn:
            self.focused.emit(self.key)
        return False

    def load(self, fv, threshold: float):
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem(fv.value)
        for c in fv.candidates:
            self.combo.addItem(c)
        if fv.raw and fv.raw != fv.value and fv.raw not in fv.candidates:
            self.combo.addItem(fv.raw)
        self.combo.setCurrentIndex(0)
        self.combo.blockSignals(False)
        self._orig = fv.value
        st = fv.status
        if st == "ok" and fv.value and fv.confidence < threshold:
            st = STATUS_WARNING
        col = STATUS_COLORS.get(st, "#FFFFFF")
        self.combo.setStyleSheet(f"QComboBox {{ background:{col}; }}")
        self.badge.setText(STATUS_TEXT.get(st, "") + (f"\n{fv.confidence:.0%}" if fv.value else ""))
        self.badge.setStyleSheet(f"background:{col}; border:1px solid #ccc; font-size:10px;")
        tips = []
        if fv.raw and fv.raw != fv.value:
            tips.append(f"OCRの読み取り: {fv.raw}")
        tips += fv.messages
        if fv.candidates:
            tips.append("▼ プルダウンに候補あり")
        self.setToolTip("\n".join(tips))

    def value(self) -> str:
        return self.combo.currentText().strip()

    def changed(self) -> bool:
        return self.value() != self._orig


def _label(text: str) -> QLabel:
    """フォームの項目名（幅をそろえて、入力欄の左端を全セクションで一直線にする）。"""
    lb = QLabel(text)
    lb.setFixedWidth(78)
    lb.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return lb


SECTIONS = [
    ("会社", ["company", "department", "title"]),
    ("氏名", ["name", "name_kana", "name_en"]),
    ("連絡先", ["email", "tel", "mobile", "fax", "url"]),
    ("所在地", ["zip", "address"]),
]


class ReviewTab(QWidget):
    dataChanged = Signal()

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.rec: CardRecord | None = None
        self._img = None
        self._records: list[CardRecord] = []
        self._build_actions()

        # 左: 名刺一覧（Outlookの受信トレイ風）
        self.filter = QComboBox()            # リボンの［表示］グループに置かれる
        self.filter.addItems(["未確認のみ", "すべて"])
        self.filter.setMinimumWidth(110)
        self.filter.currentIndexChanged.connect(lambda: self.reload())
        head = QLabel("名刺")
        head.setObjectName("PaneHeader")
        self.sub = QLabel()
        self.sub.setObjectName("PaneSub")
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._on_select)
        left = QVBoxLayout()
        left.setContentsMargins(8, 4, 0, 0)
        left.addWidget(head)
        left.addWidget(self.sub)
        left.addWidget(self.list, 1)
        lw = QWidget()
        lw.setLayout(left)

        # 中央: 名刺画像＋OCRテキスト
        self.view = ImageView()
        self.raw_text = QPlainTextEdit()
        self.raw_text.setReadOnly(True)
        self.raw_text.setPlaceholderText("OCRの生テキスト（コピーして貼り付けに使えます）")
        self.raw_box = QWidget()
        rb = QVBoxLayout(self.raw_box)
        rb.setContentsMargins(0, 0, 0, 0)
        t = QLabel("OCRの生テキスト")
        t.setObjectName("PaneSub")
        rb.addWidget(t)
        rb.addWidget(self.raw_text)
        self.raw_box.setVisible(False)
        csplit = QSplitter(Qt.Orientation.Vertical)
        csplit.addWidget(self.view)
        csplit.addWidget(self.raw_box)
        csplit.setSizes([600, 160])

        # 右: 項目フォーム（Outlookの連絡先カード風）
        self.dup_box = QFrame()
        self.dup_box.setObjectName("MessageBar")
        dl = QHBoxLayout(self.dup_box)
        dl.setContentsMargins(10, 6, 10, 6)
        self.dup_label = QLabel()
        self.dup_label.setWordWrap(True)
        self.btn_merge = QPushButton("既存データを更新")
        self.btn_merge.clicked.connect(self.merge_dup)
        self.btn_notdup = QPushButton("別人として登録")
        self.btn_notdup.clicked.connect(self.not_dup)
        dl.addWidget(self.dup_label, 1)
        dl.addWidget(self.btn_merge)
        dl.addWidget(self.btn_notdup)
        self.dup_box.setVisible(False)

        self.card_title = QLabel()
        self.card_title.setStyleSheet("font-size:17pt; font-weight:300;")
        self.card_sub = QLabel()
        self.card_sub.setObjectName("PaneSub")
        self.card_sub.setWordWrap(True)

        # 見出し行の右にも主ボタン（画面が小さくてもスクロールせずに押せるように）
        self.btn_ok_top = QPushButton("  確認済にして次へ")
        self.btn_ok_top.setObjectName("Primary")
        self.btn_ok_top.setIcon(icon("confirm", "#FFFFFF", "#FFFFFF"))
        self.btn_ok_top.setToolTip("Ctrl+Enter")
        self.btn_ok_top.clicked.connect(lambda: self.save(confirm=True))
        head_row = QHBoxLayout()
        head_row.addWidget(self.card_title, 1)
        head_row.addWidget(self.btn_ok_top, 0, Qt.AlignmentFlag.AlignTop)
        rv = QVBoxLayout()
        rv.setContentsMargins(14, 8, 14, 8)
        rv.addWidget(self.dup_box)
        rv.addLayout(head_row)
        rv.addWidget(self.card_sub)
        legend = QLabel(
            "<span style='background:#E2F0D9'>&nbsp;照合OK&nbsp;</span> "
            "<span style='background:#DDEBF7'>&nbsp;自動補正&nbsp;</span> "
            "<span style='background:#FFF2CC'>&nbsp;要確認&nbsp;</span> "
            "<span style='background:#F8CBAD'>&nbsp;エラー&nbsp;</span>"
            "<span style='color:#616161'>　マウスを乗せると補正内容／▼で候補</span>")
        rv.addWidget(legend)
        self.editors: dict[str, FieldEditor] = {}
        for title, keys in SECTIONS:
            h = QLabel(title)
            h.setStyleSheet("font-weight:bold; color:#0F6CBD; padding-top:8px; "
                            "border-bottom:1px solid #E0E0E0;")
            rv.addWidget(h)
            form = QFormLayout()
            form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
            for k in keys:
                ed = FieldEditor(k)
                ed.focused.connect(self._on_field_focus)
                self.editors[k] = ed
                form.addRow(_label(FIELD_LABELS[k]), ed)
            rv.addLayout(form)
        h = QLabel("メモ・管理")
        h.setStyleSheet("font-weight:bold; color:#0F6CBD; padding-top:8px; border-bottom:1px solid #E0E0E0;")
        rv.addWidget(h)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.extra_edits: dict[str, QLineEdit | QPlainTextEdit] = {}
        for k in EXTRA_KEYS:
            w = QPlainTextEdit() if k == "note" else QLineEdit()
            if k == "note":
                w.setMaximumHeight(64)
            if k == "exchanged_on":
                w.setPlaceholderText("YYYY-MM-DD")
            if k == "tags":
                w.setPlaceholderText("例: 展示会2026, 仕入先")
            self.extra_edits[k] = w
            form.addRow(_label(EXTRA_LABELS[k]), w)
        rv.addLayout(form)
        self.info = QLabel()
        self.info.setObjectName("PaneSub")
        self.info.setWordWrap(True)
        rv.addWidget(self.info)
        rv.addStretch()
        inner = QWidget()
        inner.setLayout(rv)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        # フォーム下部の主ボタン（Outlookの［送信］の位置づけ）
        self.btn_ok = QPushButton("  確認済にして次へ")
        self.btn_ok.setObjectName("Primary")
        self.btn_ok.setIcon(icon("confirm", "#FFFFFF", "#FFFFFF"))
        self.btn_ok.clicked.connect(lambda: self.save(confirm=True))
        self.btn_ok.setToolTip("Ctrl+Enter")
        bar = QHBoxLayout()
        bar.setContentsMargins(14, 6, 14, 10)
        hint = QLabel("Ctrl+Enter")
        hint.setObjectName("PaneSub")
        bar.addWidget(hint)
        bar.addStretch()
        bar.addWidget(self.btn_ok)
        rw = QWidget()
        rw.setMinimumWidth(440)          # フォームとボタンが右端で切れないように（狭い画面では画像側が縮む）
        rvv = QVBoxLayout(rw)
        rvv.setContentsMargins(0, 0, 0, 0)
        rvv.addWidget(scroll, 1)
        rvv.addLayout(bar)

        split = QSplitter()
        split.addWidget(lw)
        split.addWidget(csplit)
        split.addWidget(rw)
        split.setSizes([230, 620, 560])
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)     # 画面が狭いときは画像を縮め、フォームは幅を保つ
        split.setStretchFactor(2, 0)
        split.setCollapsible(2, False)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)
        self.update_actions()

    # ---------- 操作（リボンに並ぶ） ----------
    def _build_actions(self):
        A = make_action
        self.actions = {
            "confirm": A(self, "確認済にして次へ", "confirm", lambda: self.save(confirm=True), "Ctrl+Return",
                         "内容を確定し、次の未確認の名刺へ進みます。確定した会社名などは次回以降の補正に使われます",
                         "確認済に\nして次へ"),
            "save": A(self, "保存", "save", lambda: self.save(confirm=False), "Ctrl+S", "確認済にせず保存します"),
            "prev": A(self, "前の名刺", "prev", lambda: self._step(-1), "Ctrl+,"),
            "next": A(self, "次の名刺", "next", lambda: self._step(1), "Ctrl+."),
            "reocr": A(self, "再OCR", "reocr", lambda: self.reocr(auto_orient=True), None,
                       "この名刺をもう一度読み取ります（手修正した内容は上書きされます）", "再OCR"),
            "rotate": A(self, "90°回転して再OCR", "rotate", self.rotate_reocr, None,
                        "向きの判定を誤ったときに使います"),
            "merge": A(self, "既存データを更新（統合）", "merge", self.merge_dup, None,
                       "同一人物の登録済みデータを、この名刺の内容で更新します", "既存に\n統合"),
            "not_dup": A(self, "別人として登録", "not_dup", self.not_dup),
            "delete": A(self, "この名刺を削除", "trash", self.delete_current, "Ctrl+D", "", "削除"),
            "iphone": A(self, "iPhoneに追加（QRコード）", "qr", self.show_qr, None,
                        "この名刺の連絡先をQRコードで表示します。iPhoneのカメラで読み取ると連絡先に追加できます",
                        "iPhone\nに追加"),
            "raw": A(self, "OCRテキストを表示", "panel", lambda on: self.raw_box.setVisible(on), None,
                     "読み取った生のテキストを画像の下に表示します", checkable=True),
        }

    def update_actions(self):
        if not self.actions["confirm"].shortcuts()[1:]:
            self.actions["confirm"].setShortcuts([QKeySequence("Ctrl+Return"), QKeySequence("Ctrl+Enter")])
        has = self.rec is not None
        for k in ("confirm", "save", "reocr", "rotate", "delete", "iphone"):
            self.actions[k].setEnabled(has)
        dup = has and (bool(self.rec.duplicate_of) or bool(self.update_target())) and not self.rec.separate
        self.actions["merge"].setEnabled(dup)
        self.actions["not_dup"].setEnabled(dup)
        row = self.list.currentRow()
        self.actions["prev"].setEnabled(has and row > 0)
        self.actions["next"].setEnabled(has and row < len(self._records) - 1)
        self.btn_ok.setEnabled(has)
        self.btn_ok_top.setEnabled(has)

    def show_qr(self):
        if not self.rec or not self._ensure_visible():
            return
        import copy
        from .qr_dialog import QrDialog
        saved = self.rec                # 画面で直した内容をQRに反映する（DBには保存しない）
        self.rec = copy.deepcopy(saved)
        try:
            self._apply_edits()
            tmp = self.rec
        finally:
            self.rec = saved
        QrDialog(self, [tmp]).exec()

    def _step(self, d: int):
        r = self.list.currentRow() + d
        if 0 <= r < self.list.count():
            self.list.setCurrentRow(r)

    # ---------- 一覧 ----------
    def reload(self, select_id: int | None = None):
        db = self.main.db
        status = REVIEW_PENDING if self.filter.currentIndex() == 0 else None
        self._records = db.list(status=status)[::-1]   # 取込順（古い順）に確認する
        thr = self.main.cfg.review_threshold
        self.list.blockSignals(True)
        self.list.clear()
        sel_row = 0
        pending = 0
        for i, r in enumerate(self._records):
            n = r.review_count(thr)
            done = r.review_status == REVIEW_CONFIRMED
            pending += not done
            badge = "✔ 確認済" if done else (f"⚠ 要確認 {n}" if n else "未確認")
            if not done and not r.separate and self.main.db.find_email_match(r.get("email"), r.id):
                dup = "  ・更新"
            elif r.duplicate_of and not r.separate and not done:
                dup = "  ・重複?"
            else:
                dup = ""
            it = QListWidgetItem(f"{r.get('name') or '（氏名なし）'}\n{r.get('company')[:18]}\n{badge}{dup}")
            if not done and n:
                it.setForeground(QColor("#242424"))
                it.setBackground(QColor("#FFFBEA"))
            elif done:
                it.setForeground(QColor("#6B6B6B"))
            self.list.addItem(it)
            if select_id is not None and r.id == select_id:
                sel_row = i
        self.sub.setText(f"{len(self._records)} 件（未確認 {pending}）")
        self.list.blockSignals(False)
        if self._records:
            self.list.setCurrentRow(sel_row)
            self._on_select(sel_row)
        else:
            self._show(None)

    def open_record(self, rec_id: int):
        self.filter.setCurrentIndex(1)
        self.reload(select_id=rec_id)

    def _on_select(self, row: int):
        if 0 <= row < len(self._records):
            self._show(self.main.db.get(self._records[row].id))

    # ---------- 表示 ----------
    def _show(self, rec: CardRecord | None):
        self.rec = rec
        self.view.set_image(None)
        self._img = None
        if rec is None:
            self.card_title.setText("確認する名刺はありません")
            self.card_sub.setText("［取込］で名刺を読み取るか、［表示］を「すべて」にしてください")
            for ed in self.editors.values():
                ed.combo.clear()
            self.raw_text.clear()
            self.info.clear()
            self.dup_box.setVisible(False)
            self.update_actions()
            return
        p = self.main.cfg.images_dir() / rec.image_path if rec.image_path else None
        if p and p.exists():
            self._img = imread(p)
            self.view.set_image(self._img)
        thr = self.main.cfg.review_threshold
        self.card_title.setText(rec.get("name") or "（氏名なし）")
        self.card_sub.setText(" ／ ".join(x for x in (rec.get("company"), rec.get("department"),
                                                      rec.get("title")) if x))
        for k, ed in self.editors.items():
            ed.load(rec.fields[k], thr)
        for k, w in self.extra_edits.items():
            v = rec.extras.get(k, "")
            w.setPlainText(v) if isinstance(w, QPlainTextEdit) else (w.setText(v), w.setModified(False))
        self.raw_text.setPlainText("\n".join(l.text for l in rec.ocr_lines))
        st = "確認済" if rec.review_status == REVIEW_CONFIRMED else "未確認"
        self.info.setText(f"#{rec.id}  {st}  取込元: {rec.source_file} p{rec.source_page + 1}  "
                          f"登録: {rec.created_at}  更新: {rec.updated_at}")
        self._show_match_banner()
        hist = rec.history[-3:]
        if hist:
            lines = []
            for h in reversed(hist):
                ch = "、".join(f"{FIELD_LABELS.get(c['field'], c['field'])} {c['old'] or '（空）'}→{c['new']}"
                              for c in h.get("changes", [])) or "変更なし（交換日・画像を更新）"
                lines.append(f"{h.get('date', '')[:10]}: {ch}")
            self.info.setText(self.info.text() + "\n更新履歴: " + " ／ ".join(lines))
        self.update_actions()

    def update_target(self) -> int | None:
        """メールアドレスが登録済みの名刺と一致すれば、その ID（＝確認時に更新する相手）。"""
        if not self.rec or self.rec.separate or self.rec.review_status == REVIEW_CONFIRMED:
            return None
        return self.main.db.find_email_match(self.rec.get("email"), self.rec.id)

    def _show_match_banner(self):
        rec = self.rec
        target = self.update_target()
        if target:
            other = self.main.db.get(target)
            changes = self.main.db.diff(rec, other)
            ch = "<br>".join(f"・{FIELD_LABELS[k]}: {o or '（空）'} → <b>{n}</b>" for k, o, n in changes[:8]) \
                or "・項目の変更なし（交換日と名刺画像を更新）"
            self.dup_box.setObjectName("MessageBarInfo")
            self.dup_label.setText(
                f"<b>メールアドレスが登録済みの #{other.id}（{other.get('company')} {other.get('name')}）と一致</b>"
                f"<br>確認済にすると、新規登録せず <b>既存データを更新</b> します。変更点:<br>{ch}")
            self.btn_merge.setVisible(False)
            self.btn_notdup.setText("別人として新規登録")
            self.dup_box.setVisible(True)
        elif rec.duplicate_of and not rec.separate and self.main.db.get(rec.duplicate_of):
            other = self.main.db.get(rec.duplicate_of)
            self.dup_box.setObjectName("MessageBar")
            self.dup_label.setText(
                f"登録済みの名刺 #{other.id}（{other.get('company')} {other.get('name')} / "
                f"{other.get('department')} {other.get('title')}）と同一人物の可能性があります（氏名と会社名が一致）。")
            self.btn_merge.setVisible(True)
            self.btn_notdup.setText("別人として登録")
            self.dup_box.setVisible(True)
        else:
            self.dup_box.setVisible(False)
        self.dup_box.style().unpolish(self.dup_box)
        self.dup_box.style().polish(self.dup_box)

    def _on_field_focus(self, key: str):
        if self.rec:
            self.view.highlight(self.rec.fields[key].bbox)

    # ---------- 保存 ----------
    def _apply_edits(self) -> None:
        rec = self.rec
        for k, ed in self.editors.items():
            if ed.changed():
                fv = rec.fields[k]
                old = fv.value
                fv.value = ed.value()
                fv.status = STATUS_MANUAL if fv.value else STATUS_EMPTY
                fv.confidence = 1.0 if fv.value else 0.0
                fv.messages.append(f"手修正（修正前: {old}）")
        for k, w in self.extra_edits.items():
            rec.extras[k] = (w.toPlainText() if isinstance(w, QPlainTextEdit) else w.text()).strip()
        # 会社名を手で直した場合、法人番号を付け直す（辞書に完全一致が無ければ空にする）
        if self.editors["company"].changed() and not self.extra_edits["corporate_number"].isModified():
            rec.extras["corporate_number"] = self.main.pipeline().corp.exact_number(rec.get("company"))

    def _ensure_visible(self) -> bool:
        """確認画面以外から操作されたら、まず確認画面を開く（見ていない名刺を確定しないため）。"""
        if self.main.views.currentWidget() is not self:
            self.main.show_module("review")
            return False
        return True

    def save(self, confirm: bool):
        if not self.rec or not self._ensure_visible():
            return
        self._apply_edits()
        if confirm:
            target = self.update_target()        # 画面でメールを直した場合も含めて判定
            if target:
                self._merge_into(target)
                return
            mark_confirmed(self.rec)
        self.main.db.update(self.rec)
        if confirm:
            self.main.pipeline().refresh_learned()   # 確認済みデータを次の補正に活かす
        cur_row = self.list.currentRow()
        self.dataChanged.emit()
        # 次の名刺へ
        self.reload()
        if self._records:
            # 「未確認のみ」では確認済みが一覧から消えるので同じ行が次の名刺になる
            nxt = cur_row if (self.filter.currentIndex() == 0 or not confirm) else cur_row + 1
            self.list.setCurrentRow(max(0, min(nxt, len(self._records) - 1)))
        self.main.statusBar().showMessage("保存しました" + ("（確認済）" if confirm else ""), 3000)

    def delete_current(self):
        if not self.rec or not self._ensure_visible():
            return
        if QMessageBox.question(self, "削除", f"#{self.rec.id} の名刺を削除しますか？（画像も削除）") \
                != QMessageBox.StandardButton.Yes:
            return
        self.main.db.delete(self.rec.id)
        self.dataChanged.emit()
        self.reload()

    # ---------- 重複 ----------
    def merge_dup(self):
        """氏名＋会社名が一致した名刺を、手動で既存データに統合する。"""
        if not (self.rec and self.rec.duplicate_of):
            return
        self._apply_edits()
        self._merge_into(self.rec.duplicate_of)

    def _merge_into(self, target: int):
        cur_row = self.list.currentRow()
        n = len(self.main.db.diff(self.rec, self.main.db.get(target)))
        mark_confirmed(self.rec)
        dst = self.main.db.merge_into(self.rec, target)
        self.main.pipeline().refresh_learned()
        self.dataChanged.emit()
        self.main.notify(f"既存の #{dst.id}（{dst.get('name')}）を更新しました（変更 {n} 項目）")
        self.reload()
        if self._records:
            self.list.setCurrentRow(max(0, min(cur_row, len(self._records) - 1)))

    def not_dup(self):
        """別人として扱う（メールが一致しても更新しない）。"""
        if self.rec:
            self._apply_edits()
            self.rec.duplicate_of = None
            self.rec.separate = True
            self.main.db.update(self.rec)
            self.dup_box.setVisible(False)
            self.dataChanged.emit()
            self.update_actions()

    # ---------- 再OCR ----------
    def reocr(self, auto_orient: bool):
        if not (self.rec and self._img is not None):
            return
        pipe = self.main.pipeline()
        problems = pipe.check()
        if problems:
            QMessageBox.warning(self, "OCRエンジン", "\n".join(problems))
            return
        rec, img, cfg = self.rec, self._img, self.main.cfg

        def job(progress=None):
            mode = cfg.orientation_mode
            if not auto_orient:
                cfg.orientation_mode = "none"
            try:
                new = pipe.process_card(img, rec.source_file, rec.source_page, save=False)
                return new, pipe.last_image
            finally:
                cfg.orientation_mode = mode

        def done(result):
            self.main.set_busy(False)
            new, new_img = result
            if auto_orient and new_img is not None and rec.image_path:
                self._img = new_img
                imwrite(cfg.images_dir() / rec.image_path, new_img)
            rec.fields = new.fields
            rec.ocr_lines = new.ocr_lines
            for k, v in new.extras.items():
                if v and not rec.extras.get(k):
                    rec.extras[k] = v
            self.main.db.update(rec)
            self._show(rec)

        self._worker = FuncWorker(job)   # Windows OCR はUIスレッド外で実行する
        self._worker.done.connect(done)
        self._worker.failed.connect(lambda m: (self.main.set_busy(False),
                                               QMessageBox.critical(self, "再OCR", m)))
        self.main.set_busy(True)
        self._worker.start()

    def rotate_reocr(self):
        if not (self.rec and self._img is not None and self.rec.image_path):
            return
        self._img = rotate90(self._img, 90)
        imwrite(self.main.cfg.images_dir() / self.rec.image_path, self._img)
        self.view.set_image(self._img)
        self.reocr(auto_orient=False)
