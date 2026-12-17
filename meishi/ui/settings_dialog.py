"""設定ダイアログ（OCRエンジン・判定しきい値・辞書の取込・OCR診断）。"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QListWidget, QStackedWidget, QWidget, QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QComboBox,
                               QLineEdit, QPushButton, QSpinBox, QDoubleSpinBox, QCheckBox,
                               QLabel, QGroupBox, QFileDialog, QDialogButtonBox, QMessageBox,
                               QPlainTextEdit)

from ..dictionaries import build_postal_db, build_corp_db, PostalDict, CorpDict
from ..ocr import create_engine, engine_choices
from ..imaging import imread, prepare_for_ocr
from .workers import FuncWorker


class SettingsDialog(QDialog):
    def __init__(self, main):
        super().__init__(main)
        self.main = main
        cfg = main.cfg
        self.setWindowTitle("名刺スキャナのオプション")
        self.resize(820, 600)
        self._workers = []

        # --- OCR ---
        g1 = QGroupBox("OCR")
        f1 = QFormLayout(g1)
        self.eng = QComboBox()
        self.eng2 = QComboBox()
        self.eng2.addItem("使わない", "none")
        for k, label in engine_choices():
            self.eng.addItem(label, k)
            self.eng2.addItem(label, k)
        self.eng.setCurrentIndex(max(0, self.eng.findData(cfg.ocr_engine)))
        self.eng2.setCurrentIndex(max(0, self.eng2.findData(cfg.ocr_secondary_engine)))
        self.eng_status = QLabel()
        self.eng_status.setWordWrap(True)
        btn_chk = QPushButton("エンジンを確認")
        btn_chk.clicked.connect(self.check_engines)
        btn_test = QPushButton("画像でOCRテスト…")
        btn_test.clicked.connect(self.ocr_test)
        r = QHBoxLayout()
        r.addWidget(btn_chk)
        r.addWidget(btn_test)
        r.addStretch()
        self.tess = QLineEdit(cfg.tesseract_cmd)
        self.tess.setPlaceholderText(r"例: C:\Program Files\Tesseract-OCR\tesseract.exe（PATHにあれば空欄）")
        btn_t = QPushButton("参照…")
        btn_t.clicked.connect(self._browse_tess)
        rt = QHBoxLayout()
        rt.addWidget(self.tess, 1)
        rt.addWidget(btn_t)
        self.orient = QComboBox()
        for k, v in (("auto4", "自動（4方向）"), ("auto2", "自動（正立/逆さのみ・高速）"), ("none", "回転しない")):
            self.orient.addItem(v, k)
        self.orient.setCurrentIndex(max(0, self.orient.findData(cfg.orientation_mode)))
        self.width_ = QSpinBox()
        self.width_.setRange(800, 4000)
        self.width_.setSingleStep(100)
        self.width_.setValue(cfg.ocr_target_width)
        self.contrast = QCheckBox("コントラスト補正（CLAHE）")
        self.contrast.setChecked(cfg.enhance_contrast)
        f1.addRow("主エンジン", self.eng)
        f1.addRow("副エンジン（突き合わせ）", self.eng2)
        f1.addRow("", r)
        f1.addRow("", self.eng_status)
        f1.addRow("Tesseractのパス", rt)
        f1.addRow("向きの判定", self.orient)
        f1.addRow("OCR時の画像幅(px)", self.width_)
        f1.addRow("", self.contrast)

        # --- 判定 ---
        g2 = QGroupBox("補正・判定")
        f2 = QFormLayout(g2)
        self.thr = QDoubleSpinBox()
        self.thr.setRange(0.5, 0.99)
        self.thr.setSingleStep(0.05)
        self.thr.setValue(cfg.review_threshold)
        self.c_fix = QDoubleSpinBox()
        self.c_fix.setRange(70, 100)
        self.c_fix.setValue(cfg.company_auto_fix_score)
        self.c_sug = QDoubleSpinBox()
        self.c_sug.setRange(50, 99)
        self.c_sug.setValue(cfg.company_suggest_score)
        self.keep = QCheckBox("取込元のスキャン画像も data/scans に保存する")
        self.keep.setChecked(cfg.keep_original_scans)
        self.xl = QCheckBox("Excel出力で要確認セルを色付けする")
        self.xl.setChecked(cfg.excel_highlight_review)
        f2.addRow("要確認とする信頼度（未満）", self.thr)
        f2.addRow("会社名を辞書で自動置換する一致度", self.c_fix)
        f2.addRow("会社名の候補を出す一致度", self.c_sug)
        f2.addRow("", self.keep)
        f2.addRow("", self.xl)

        # --- 辞書 ---
        g3 = QGroupBox("オフライン辞書（ダウンロード済みファイルを取り込む）")
        f3 = QVBoxLayout(g3)
        self.postal_label = QLabel()
        self.corp_label = QLabel()
        b_p = QPushButton("郵便番号データを取込…（KEN_ALL.CSV / utf_ken_all.csv / JIGYOSYO.CSV）")
        b_p.clicked.connect(self.import_postal)
        b_c = QPushButton("法人番号データを取込…（国税庁CSV / ZIP、複数選択可）")
        b_c.clicked.connect(self.import_corp)
        self.active_only = QCheckBox("閉鎖済みの法人は除く")
        self.active_only.setChecked(True)
        self.dict_msg = QLabel()
        self.dict_msg.setWordWrap(True)
        b_terms = QPushButton("業務用語リストを開く（部署名などの補正用）")
        b_terms.clicked.connect(self.open_terms)
        f3.addWidget(self.postal_label)
        f3.addWidget(b_p)
        f3.addWidget(self.corp_label)
        rc = QHBoxLayout()
        rc.addWidget(b_c, 1)
        rc.addWidget(self.active_only)
        f3.addLayout(rc)
        f3.addWidget(b_terms)
        f3.addWidget(self.dict_msg)
        self._refresh_dict_labels()

        # --- データ ---
        g4 = QGroupBox("データ保存先（DB・名刺画像・辞書・ログ）")
        f4 = QHBoxLayout(g4)
        self.data_dir = QLabel(str(cfg.data_path()))
        self.data_dir.setWordWrap(True)
        b_open = QPushButton("フォルダを開く")
        b_open.clicked.connect(lambda: _open_folder(cfg.data_path()))
        f4.addWidget(self.data_dir, 1)
        f4.addWidget(b_open)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept_)
        bb.rejected.connect(self.reject)
        # Office の［オプション］画面と同じ「左に分類・右に設定」の構成
        nav = QListWidget()
        nav.setObjectName("OptionsNav")
        nav.setFixedWidth(170)
        pages = QStackedWidget()
        for title, g in (("OCR", g1), ("補正と判定", g2), ("辞書", g3), ("データ", g4)):
            nav.addItem(title)
            pw = QWidget()
            pv = QVBoxLayout(pw)
            pv.setContentsMargins(18, 4, 18, 4)
            g.setTitle(g.title())
            pv.addWidget(g)
            pv.addStretch()
            pages.addWidget(pw)
        nav.currentRowChanged.connect(pages.setCurrentIndex)
        nav.setCurrentRow(0)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(nav)
        body.addWidget(pages, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 10)
        lay.addLayout(body, 1)
        bl = QHBoxLayout()
        bl.setContentsMargins(0, 0, 14, 0)
        bl.addStretch()
        bl.addWidget(bb)
        lay.addLayout(bl)
        bb.button(QDialogButtonBox.StandardButton.Ok).setDefault(True)
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("キャンセル")

    def open_page(self, name: str):
        nav = self.findChild(QListWidget, "OptionsNav")
        items = nav.findItems(name, Qt.MatchFlag.MatchExactly)
        if items:
            nav.setCurrentItem(items[0])

    # ---------- OCR ----------
    def _browse_tess(self):
        p, _ = QFileDialog.getOpenFileName(self, "tesseract.exe を選択", "", "tesseract (tesseract*)")
        if p:
            self.tess.setText(p)

    def _tmp_cfg(self):
        import copy
        c = copy.copy(self.main.cfg)
        c.tesseract_cmd = self.tess.text().strip()
        return c

    def check_engines(self):
        out = []
        for k, label in engine_choices():
            eng = create_engine(k, self._tmp_cfg())
            ok, why = eng.available()
            out.append(f"{'✔' if ok else '✖'} {label}" + ("" if ok else f" … {why}"))
        self.eng_status.setText("\n".join(out))

    def ocr_test(self):
        p, _ = QFileDialog.getOpenFileName(self, "テスト画像（名刺1枚）", "", "画像 (*.png *.jpg *.jpeg *.tif *.bmp)")
        if not p:
            return
        eng = create_engine(self.eng.currentData(), self._tmp_cfg())
        ok, why = eng.available()
        if not ok:
            QMessageBox.warning(self, "OCRテスト", why)
            return
        img, _ = prepare_for_ocr(imread(p), self.width_.value(), self.contrast.isChecked())
        w = FuncWorker(lambda progress=None: eng.recognize(img))   # UIスレッド外で実行
        w.done.connect(self._show_ocr_result)
        w.failed.connect(lambda m: QMessageBox.critical(self, "OCRテスト", m))
        self._workers.append(w)
        w.start()

    def _show_ocr_result(self, lines):
        d = QDialog(self)
        d.setWindowTitle("OCRテスト結果")
        t = QPlainTextEdit("\n".join(f"[{l.confidence if l.confidence is not None else '-'}] {l.text}"
                                     for l in lines))
        QVBoxLayout(d).addWidget(t)
        d.resize(600, 400)
        d.exec()

    # ---------- 辞書 ----------
    def _refresh_dict_labels(self):
        cfg = self.main.cfg
        pd = PostalDict(cfg.postal_db_path())
        n = pd.con.execute("SELECT count(*) FROM postal").fetchone()[0] if pd.ok else 0
        self.postal_label.setText(f"郵便番号辞書: {'未取込' if not n else f'{n:,} 件'}")
        cd = CorpDict(cfg.corp_db_path())
        self.corp_label.setText(f"法人番号辞書: {'未取込' if not cd.ok else f'{cd.count():,} 件'}"
                                + ("" if not cd.ok or cd.fts else "（全文索引なし・低速）"))

    def _run_build(self, func, *args, **kw):
        w = FuncWorker(func, *args, **kw)
        w.message.connect(self.dict_msg.setText)
        w.done.connect(lambda n: (self.dict_msg.setText(f"完了: {n:,} 件"), self._refresh_dict_labels(),
                                  self.main.reset_pipeline()))
        w.failed.connect(lambda m: QMessageBox.critical(self, "辞書の取込", m))
        self._workers.append(w)
        w.start()

    def import_postal(self):
        files, _ = QFileDialog.getOpenFileNames(self, "郵便番号CSV（複数可）", "", "CSV/ZIP (*.csv *.CSV *.zip)")
        if files:
            self.main.reset_pipeline(close_only=True)
            self._run_build(build_postal_db, self.main.cfg.postal_db_path(), [Path(f) for f in files])

    def import_corp(self):
        files, _ = QFileDialog.getOpenFileNames(self, "法人番号CSV/ZIP（複数可）", "", "CSV/ZIP (*.csv *.zip)")
        if files:
            self.main.reset_pipeline(close_only=True)
            self._run_build(build_corp_db, self.main.cfg.corp_db_path(), [Path(f) for f in files],
                            active_only=self.active_only.isChecked())

    def open_terms(self):
        p = self.main.cfg.dict_dir() / "terms.txt"
        if not p.exists():
            p.write_text("# 部署名・役職名などの補正に使う語（1行1語、3文字以上）\n# 例:\n# 電装設計\n# 車両制御開発\n",
                         encoding="utf-8")
        _open_folder(p)

    # ---------- 保存 ----------
    def accept_(self):
        cfg = self.main.cfg
        cfg.ocr_engine = self.eng.currentData()
        cfg.ocr_secondary_engine = self.eng2.currentData()
        cfg.tesseract_cmd = self.tess.text().strip()
        cfg.orientation_mode = self.orient.currentData()
        cfg.ocr_target_width = self.width_.value()
        cfg.enhance_contrast = self.contrast.isChecked()
        cfg.review_threshold = round(self.thr.value(), 2)
        cfg.company_auto_fix_score = self.c_fix.value()
        cfg.company_suggest_score = self.c_sug.value()
        cfg.keep_original_scans = self.keep.isChecked()
        cfg.excel_highlight_review = self.xl.isChecked()
        cfg.save()
        self.main.reset_pipeline()
        self.accept()


def _open_folder(p: Path):
    try:
        if sys.platform == "win32":
            os.startfile(str(p))  # noqa
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p)])
    except Exception:
        pass
