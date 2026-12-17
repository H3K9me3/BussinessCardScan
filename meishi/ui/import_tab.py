"""取込ビュー: スキャン画像/PDFを読み込み → 名刺枠を検出・手修正 → OCR実行。

操作はすべて self.actions（QAction）として定義し、リボンに並べる（main_window.py）。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QListWidget, QListWidgetItem,
                               QFileDialog, QLabel, QMessageBox, QSplitter, QStackedWidget)

from ..imaging import load_pages_with_meta, IMAGE_EXTS, PDF_EXTS, imwrite
from ..detect import whole_image_quad
from .image_view import ImageView
from .ribbon import make_action
from .workers import OcrWorker, OcrJob


class PageEntry:
    def __init__(self, path: Path, page_no: int, img: np.ndarray, dpi=None):
        self.path, self.page_no, self.img, self.dpi = path, page_no, img, dpi
        self.quads: list[np.ndarray] | None = None   # None = 未検出
        self.done = False

    def title(self) -> str:
        n = "未検出" if self.quads is None else f"名刺 {len(self.quads)} 枚"
        mark = "✔ 登録済  " if self.done else ""
        return f"{self.path.name}\n{mark}p{self.page_no + 1} ・ {n}"


class ImportTab(QWidget):
    ocrFinished = Signal(list)   # 登録したレコードID

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.pages: list[PageEntry] = []
        self.worker: OcrWorker | None = None
        self._current: PageEntry | None = None
        self._build_actions()

        # 左: ページ一覧（Outlookのメール一覧のようなペイン）
        head = QLabel("スキャン画像")
        head.setObjectName("PaneHeader")
        self.sub = QLabel("画像・PDFをここへドラッグ")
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

        # 中央: 画像（空のときは案内を表示）
        self.view = ImageView()
        self.view.quadsChanged.connect(self._sync_quads)
        self.view.clickedAt.connect(self._add_at)
        self.empty = QLabel(
            "<div style='text-align:center; color:#616161;'>"
            "<p style='font-size:15pt; color:#242424;'>名刺をスキャンした画像を追加してください</p>"
            "<p>リボンの［ファイルを追加］、またはこの画面へドラッグ＆ドロップ<br>"
            "（PNG / JPEG / TIFF / PDF。A4に複数枚並べたスキャンに対応）</p>"
            "<p style='margin-top:18px;'>コツ: 300dpi以上／名刺の上に黒い紙をかぶせると切り出しが確実</p></div>")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.center = QStackedWidget()
        self.center.addWidget(self.empty)
        self.center.addWidget(self.view)
        self.hint = QLabel("赤枠＝切り出し範囲。角の丸をドラッグで調整／枠をクリックして Delete で削除／"
                           "［枠を追加］をオンにして、抜けた名刺をクリック（自動で枠）またはドラッグ。ホイールで拡大縮小。")
        self.hint.setObjectName("MessageBarInfo")
        self.hint.setWordWrap(True)
        self.hint.setContentsMargins(8, 4, 8, 4)
        self.hint.setVisible(False)
        cv = QVBoxLayout()
        cv.setContentsMargins(0, 4, 4, 0)
        cv.addWidget(self.hint)
        cv.addWidget(self.center, 1)
        cw = QWidget()
        cw.setLayout(cv)

        split = QSplitter()
        split.addWidget(lw)
        split.addWidget(cw)
        split.setStretchFactor(1, 4)
        split.setSizes([260, 1000])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)
        self.setAcceptDrops(True)
        self.update_actions()

    # ---------- 操作（リボンに並ぶ） ----------
    def _build_actions(self):
        A = make_action
        self.actions = {
            "add_files": A(self, "ファイルを追加", "add_file", self.add_files, "Ctrl+O",
                           "スキャン画像・PDFを読み込みます", "ファイルを\n追加"),
            "add_folder": A(self, "フォルダーを追加", "add_folder", self.add_folder, None,
                            "フォルダー内の画像・PDFをまとめて読み込みます"),
            "remove_page": A(self, "一覧から外す", "remove_page", self.remove_page),
            "redetect": A(self, "枠を再検出", "detect", self.redetect, None,
                          "名刺の位置を自動で探し直します", "枠を\n再検出"),
            "add_frame": A(self, "枠を追加", "add_frame", self._toggle_add, None,
                           "取りこぼした名刺を<b>クリック</b>すると枠を自動で作ります（うまく合わなければ<b>ドラッグ</b>で四角を描く）",
                           "枠を\n追加", checkable=True),
            "delete_frame": A(self, "選択した枠を削除", "delete_frame",
                              lambda: (self.view.delete_selected(), self._sync_quads()), None,
                              "クリックで選んだ枠を削除します（Delete キーでも可）"),
            "whole": A(self, "画像全体を1枚にする", "whole", self.whole_as_one),
            "single": A(self, "1ファイル＝名刺1枚", "single", None, None,
                        "名刺を1枚ずつスキャンした画像のときにオン", checkable=True),
            "run_page": A(self, "このページをOCR", "ocr_page", lambda: self.run_ocr(False), None,
                          "表示中のページの名刺だけを読み取ります", "このページ\nをOCR"),
            "run_all": A(self, "全ページをOCRして登録", "ocr_all", lambda: self.run_ocr(True), "F5",
                         "未処理のページをすべて読み取り、データベースに登録します", "全ページ\nをOCR"),
            "backing": A(self, "裏当て台紙を作る（PDF）", "backing", self.make_backing, None,
                         "名刺の上にかぶせる黒い台紙を印刷用PDFで作ります。枠の検出が安定します", "裏当て\n台紙"),
            "diag": A(self, "診断用画像を保存", "info", self.save_diagnostics, None,
                      "文字を消した画像に検出結果の枠を重ねて保存します（個人情報なしで問題の相談に使えます）"),
            "stop": A(self, "中止", "stop", lambda: self.worker and self.worker.stop(), "Esc",
                      "OCRを途中で止めます（それまでの分は登録されます）", "中止"),
        }

    def _toggle_add(self, on: bool):
        self.view.set_add_mode(on)

    def make_backing(self):
        from PySide6.QtWidgets import QInputDialog
        from ..backing_sheet import make_backing_pdf
        paper, ok = QInputDialog.getItem(self, "裏当て台紙", "用紙サイズ", ["A4", "A3"], 0, False)
        if not ok:
            return
        p, _ = QFileDialog.getSaveFileName(self, "裏当て台紙を保存", str(Path.home() / f"名刺スキャナ_裏当て台紙_{paper}.pdf"),
                                           "PDF (*.pdf)")
        if p:
            make_backing_pdf(Path(p), paper)
            QMessageBox.information(self, "裏当て台紙",
                                    f"{p}\n\n使い方: 原稿台に名刺を下向きに並べ（5mm以上あける）、印刷した台紙を"
                                    "黒い面を下にしてかぶせ、ふたを閉じてスキャンします。黒い色画用紙でも代用できます。")

    def save_diagnostics(self):
        from ..diagnostics import export_diagnostic
        self._sync_quads()
        targets = [p for p in self.pages if p.quads is not None]
        if not targets:
            return
        d = QFileDialog.getExistingDirectory(self, "診断用画像の保存先", str(Path.home()))
        if not d:
            return
        for pg in targets:
            export_diagnostic(pg.img, pg.quads, Path(d), f"{pg.path.stem}_p{pg.page_no + 1}",
                              {"手修正後の枠": True, "1ファイル1枚モード": self.actions["single"].isChecked()})
        QMessageBox.information(self, "診断用画像",
                                f"{len(targets)} ページ分を保存しました。\n{d}\n\n文字は自動で消していますが、"
                                "送る前に画像を開いて、読める文字が残っていないか必ず確認してください。")

    def _add_at(self, x: float, y: float):
        """取りこぼした名刺をクリック → その周辺だけ再検出して枠を作る。"""
        if not self._current:
            return
        from ..detect import detect_at
        self._sync_quads()
        q = detect_at(self._current.img, x, y, self._current.quads or [])
        self.view.add_quad(q)
        self._sync_quads()
        self.main.notify("枠を追加しました（ずれていれば角の丸をドラッグして調整）")

    def update_actions(self):
        running = bool(self.worker and self.worker.isRunning())
        has = self._current is not None
        a = self.actions
        for k in ("redetect", "add_frame", "delete_frame", "whole", "run_page", "remove_page", "diag"):
            a[k].setEnabled(has and not running)
        a["run_all"].setEnabled(bool(self.pages) and not running)
        a["stop"].setEnabled(running)
        for k in ("add_files", "add_folder"):
            a[k].setEnabled(not running)

    # ---------- ドラッグ＆ドロップ ----------
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self._load_paths([Path(u.toLocalFile()) for u in e.mimeData().urls()])

    # ---------- ファイル ----------
    def add_files(self):
        cfg = self.main.cfg
        exts = " ".join(f"*{x}" for x in sorted(IMAGE_EXTS | PDF_EXTS))
        files, _ = QFileDialog.getOpenFileNames(self, "スキャン画像/PDFを選択", cfg.last_open_dir,
                                                f"画像・PDF ({exts})")
        if files:
            cfg.last_open_dir = str(Path(files[0]).parent)
            cfg.save()
            self._load_paths([Path(f) for f in files])

    def add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "フォルダーを選択", self.main.cfg.last_open_dir)
        if d:
            self.main.cfg.last_open_dir = d
            self._load_paths([Path(d)])

    def _load_paths(self, paths: list[Path]):
        added = 0
        for p in paths:
            if p.is_dir():
                added += self._load_paths(sorted(x for x in p.iterdir()
                                                 if x.suffix.lower() in IMAGE_EXTS | PDF_EXTS)) or 0
                continue
            if p.suffix.lower() not in IMAGE_EXTS | PDF_EXTS:
                continue
            try:
                for i, (img, meta) in enumerate(load_pages_with_meta(p)):
                    self.pages.append(PageEntry(p, i, img, dpi=meta.get("dpi")))
                    added += 1
            except Exception as ex:
                QMessageBox.warning(self, "読込エラー", f"{p.name}\n{ex}")
        if added:
            self._detect_pending()
            self._refresh_list(select=len(self.pages) - added)
            self.main.notify(f"{added} ページを読み込みました")
        return added

    def _detect_pending(self):
        pipe = self.main.pipeline()
        single = self.actions["single"].isChecked()
        for pg in self.pages:
            if pg.quads is None:
                pg.quads = [whole_image_quad(pg.img)] if single else pipe.detect(pg.img, dpi=pg.dpi)

    def _refresh_list(self, select: int | None = None):
        cur = self.list.currentRow() if select is None else select
        self.list.blockSignals(True)
        self.list.clear()
        for pg in self.pages:
            self.list.addItem(QListWidgetItem(pg.title()))
        self.list.blockSignals(False)
        n = sum(len(p.quads or []) for p in self.pages)
        self.sub.setText(f"{len(self.pages)} ページ ・ 名刺 {n} 枚" if self.pages else "画像・PDFをここへドラッグ")
        if self.pages:
            self.list.setCurrentRow(max(0, min(cur, len(self.pages) - 1)))
            self._on_select(self.list.currentRow())
        else:
            self.view.set_image(None)
            self._current = None
            self.center.setCurrentWidget(self.empty)
            self.hint.setVisible(False)
        self.update_actions()

    def _on_select(self, row: int):
        self._sync_quads()
        if row < 0 or row >= len(self.pages):
            return
        pg = self.pages[row]
        self._current = pg
        self.center.setCurrentWidget(self.view)
        self.hint.setVisible(True)
        self.view.set_image(pg.img)
        self.view.set_quads(pg.quads or [])
        self.update_actions()

    def _sync_quads(self):
        if self._current is not None and self.view._pix is not None:
            self._current.quads = self.view.quads()
            row = self.pages.index(self._current) if self._current in self.pages else -1
            if row >= 0 and self.list.item(row):
                self.list.item(row).setText(self._current.title())
            n = sum(len(p.quads or []) for p in self.pages)
            self.sub.setText(f"{len(self.pages)} ページ ・ 名刺 {n} 枚")

    def remove_page(self):
        row = self.list.currentRow()
        if 0 <= row < len(self.pages):
            self._current = None
            del self.pages[row]
            self._refresh_list(select=row)

    def redetect(self):
        if not self._current:
            return
        self._current.quads = self.main.pipeline().detect(
            self._current.img, single_card_hint=self.actions["single"].isChecked(), dpi=self._current.dpi)
        self.view.set_quads(self._current.quads)
        self._sync_quads()

    def whole_as_one(self):
        if not self._current:
            return
        self._current.quads = [whole_image_quad(self._current.img)]
        self.view.set_quads(self._current.quads)
        self._sync_quads()

    # ---------- OCR ----------
    def run_ocr(self, all_pages: bool):
        self._sync_quads()
        targets = [p for p in self.pages if not p.done] if all_pages else \
            ([self._current] if self._current else [])
        targets = [p for p in targets if p.quads]
        if not targets:
            QMessageBox.information(self, "OCR", "OCRする名刺枠がありません。")
            return
        pipe = self.main.pipeline()
        problems = pipe.check()
        if problems:
            QMessageBox.warning(self, "OCRエンジン", "\n".join(problems) + "\n\n［ファイル］→［オプション］で確認してください。")
            return
        if self.main.cfg.keep_original_scans:
            for p in targets:
                imwrite(self.main.cfg.scans_dir() / f"{p.path.stem}_p{p.page_no + 1}.png", p.img)
        jobs = [OcrJob(p.img, p.quads, p.path.name, p.page_no) for p in targets]
        self._running_pages = targets
        self.worker = OcrWorker(pipe, jobs)
        self.worker.progress.connect(lambda d, t, m: self.main.show_progress(d, t, m))
        self.worker.finished_ok.connect(self._on_done)
        self.worker.failed.connect(self._on_failed)
        self.actions["add_frame"].setChecked(False)
        self.worker.start()
        self.main.set_busy(True)
        self.update_actions()

    def _on_done(self, ids: list):
        self.main.set_busy(False)
        self.main.hide_progress()
        total = sum(len(p.quads) for p in self._running_pages)
        if len(ids) == total:
            for p in self._running_pages:
                p.done = True
        self.worker = None
        self._refresh_list()
        self.main.notify(f"{len(ids)} 枚を登録しました。確認画面で内容を確認してください。")
        self.ocrFinished.emit(ids)

    def _on_failed(self, msg: str):
        self.main.set_busy(False)
        self.main.hide_progress()
        self.worker = None
        self.update_actions()
        QMessageBox.critical(self, "OCRエラー", msg + "\n\n詳細は data/logs/app.log を参照してください。")
