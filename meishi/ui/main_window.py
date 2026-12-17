"""メインウィンドウ（Office風: タイトル帯＋リボン＋左ナビ＋本体＋ステータスバー＋ファイル画面）。

  ┌ タイトル帯: クイックアクセス | 名刺スキャナ | 検索ボックス | ヘルプ ┐
  ├ リボン: ［ファイル］ホーム 取込 確認 一覧・出力 表示              ┤
  ├ 左ナビ │ 本体（取込／確認／一覧 を切替）                       ┤
  └ ステータスバー: 件数 | メッセージ | 進捗 | OCRエンジン | ズーム  ┘
"""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import (QMainWindow, QMessageBox, QApplication, QWidget, QVBoxLayout,
                               QHBoxLayout, QLabel, QLineEdit, QToolButton, QStackedWidget,
                               QSlider, QProgressBar, QGridLayout, QSizePolicy)

from .. import __version__
from ..config import AppConfig
from ..db import Database
from ..dictionaries import PostalDict, CorpDict
from ..models import REVIEW_PENDING
from ..pipeline import Pipeline
from .icons import icon
from .import_tab import ImportTab
from .review_tab import ReviewTab
from .list_tab import ListTab
from .ribbon import Ribbon, NavRail, make_action
from .settings_dialog import SettingsDialog, _open_folder
from . import theme

HELP = """<h3>名刺スキャナ（オフラインOCR）</h3>
<ol>
<li><b>取込</b>: A4に並べてスキャンした画像/PDFを追加（ドラッグ＆ドロップ可）。赤枠を確認・修正して［全ページをOCR］(F5)。</li>
<li><b>確認</b>: 色付きの項目を中心に確認。▼で候補を選べます。Ctrl+Enter で確認済にして次へ。Ctrl+, / Ctrl+. で前後の名刺。</li>
<li><b>一覧・出力</b>: 上の検索ボックスで横断検索。Excel / CSV / JSON / Outlook連絡先(vCard) に出力。</li>
</ol>
<p><b>精度を上げるコツ</b>: 300dpi以上でスキャン／名刺の上に黒い紙をかぶせてスキャン（切り出しが確実）／
［ファイル］→［オプション］→［辞書］で郵便番号・法人番号の辞書を取り込む／確認済みの名刺が増えるほど会社名の補正が賢くなります。</p>
<p>すべての処理はこのPC内で完結し、外部への通信は行いません。</p>"""

MODULES = ("import", "review", "list")


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.cfg = AppConfig.load()
        self.db = Database(self.cfg.db_path(), self.cfg.images_dir())
        self._pipeline: Pipeline | None = None
        self.setWindowTitle("名刺スキャナ")
        self._fit_to_screen()
        self.setStyleSheet(theme.STYLE)

        # ---- 本体ビュー ----
        self.import_tab = ImportTab(self)
        self.review_tab = ReviewTab(self)
        self.list_tab = ListTab(self)
        self.views = QStackedWidget()
        for w in (self.import_tab, self.review_tab, self.list_tab):
            self.views.addWidget(w)
        self._module = "import"

        self._build_app_actions()
        self.ribbon = self._build_ribbon()
        self.nav = NavRail()
        self.nav.add("import", "取込", "nav_import", "Ctrl+1")
        self.nav.add("review", "確認", "nav_review", "Ctrl+2")
        self.nav.add("list", "一覧", "nav_list", "Ctrl+3")
        self.nav.changed.connect(self.show_module)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self.nav)
        body.addWidget(self.views, 1)
        normal = QWidget()
        nv = QVBoxLayout(normal)
        nv.setContentsMargins(0, 0, 0, 0)
        nv.setSpacing(0)
        nv.addWidget(self._build_title_bar())
        nv.addWidget(self.ribbon)
        nv.addLayout(body, 1)

        self.root = QStackedWidget()
        self.root.addWidget(normal)
        self.backstage = self._build_backstage()
        self.root.addWidget(self.backstage)
        self.setCentralWidget(self.root)
        self._build_status_bar()

        # ---- 連携 ----
        self.import_tab.ocrFinished.connect(self._after_ocr)
        self.review_tab.dataChanged.connect(self._refresh_counts)
        self.list_tab.dataChanged.connect(self._refresh_counts)
        self.list_tab.openRequested.connect(self._open_in_review)
        for v in (self.import_tab.view, self.review_tab.view):
            v.zoomChanged.connect(self._on_zoom_changed)

        self.list_tab.reload()
        self.review_tab.reload()
        self._refresh_counts()
        self.show_module("review" if self.db.count(REVIEW_PENDING) else "import")
        if not self.cfg.config_file().exists():
            self.cfg.save()

    def _fit_to_screen(self):
        """前回のウィンドウ位置・大きさを復元。無ければ画面の作業領域（タスクバーを除く）に収まる大きさで開く。
        ノートPC（125〜150%拡大）では 1500×920 が画面からはみ出し、右下のボタンが見えなくなるため。"""
        from PySide6.QtCore import QByteArray
        geo = self.cfg.extra.get("window_geometry")
        if geo and self.restoreGeometry(QByteArray.fromBase64(geo.encode())):
            scr = self.screen().availableGeometry()
            if scr.contains(self.frameGeometry().topLeft()) and self.frameGeometry().height() <= scr.height():
                return
        scr = self.screen().availableGeometry()
        w, h = min(1500, scr.width() - 40), min(920, scr.height() - 60)
        self.resize(w, h)
        self.move(scr.x() + (scr.width() - w) // 2, scr.y() + max(0, (scr.height() - h) // 2 - 10))
        if scr.width() < 1400 or scr.height() < 860:
            self.setWindowState(Qt.WindowState.WindowMaximized)

    # =============== アプリ全体の操作 ===============
    def _build_app_actions(self):
        A = make_action
        self.app_actions = {
            "options": A(self, "オプション", "settings", self.open_settings, "Ctrl+Alt+O",
                         "OCRエンジン・判定のしきい値・辞書などの設定", "オプ\nション"),
            "dictionary": A(self, "辞書の取込", "dictionary", lambda: self.open_settings("辞書"), None,
                            "郵便番号・法人番号の辞書を取り込み、住所や会社名の補正精度を上げます", "辞書の\n取込"),
            "data_folder": A(self, "データフォルダーを開く", "folder_open",
                             lambda: _open_folder(self.cfg.data_path())),
            "help": A(self, "使い方", "help", self.show_help, "F1"),
            "evaluate": A(self, "精度レポート", "info", self.show_eval, None,
                          "確認済みの名刺を正解として、自動判定の正解率と見逃しを表示します"),
            "zoom_in": A(self, "拡大", "zoom_in", lambda: self._zoom(1.25), "Ctrl++"),
            "zoom_out": A(self, "縮小", "zoom_out", lambda: self._zoom(0.8), "Ctrl+-"),
            "fit": A(self, "全体を表示", "fit", self._fit, "Ctrl+0", "", "全体を\n表示"),
            "nav": A(self, "ナビゲーション", "panel", lambda on: hasattr(self, "nav") and self.nav.setVisible(on), None,
                     "左のモジュール切替を表示／非表示", checkable=True),
            "collapse": A(self, "リボンを折りたたむ", "collapse", lambda: self.ribbon.toggle_collapsed(), "Ctrl+F1"),
        }
        self.app_actions["nav"].setChecked(True)
        for a in self.app_actions.values():
            self.addAction(a)
        # ショートカットをどの画面からでも効かせる（表専用のキーは除く）
        for t in (self.import_tab, self.review_tab, self.list_tab):
            for a in t.actions.values():
                if a.shortcutContext() != Qt.ShortcutContext.WidgetWithChildrenShortcut:
                    self.addAction(a)

    def _build_ribbon(self) -> Ribbon:
        rb = Ribbon()
        rb.fileClicked.connect(self.open_backstage)
        ia, ra, la, aa = (self.import_tab.actions, self.review_tab.actions,
                          self.list_tab.actions, self.app_actions)

        # ホーム: よく使う操作を1か所に
        p = rb.add_tab("home", "ホーム")
        g = p.add_group("取り込み")
        g.add_large(ia["add_files"])
        g.add_large(ia["run_all"])
        g = p.add_group("確認")
        g.add_large(ra["confirm"])
        g.add_smalls([ra["save"], ra["prev"], ra["next"]])
        g = p.add_group("出力")
        g.add_large(la["excel"])
        g.add_large(la["outlook"])
        g = p.add_group("精度")
        g.add_large(aa["dictionary"])
        g.add_large(aa["options"])

        p = rb.add_tab("import", "取込")
        g = p.add_group("ファイル")
        g.add_large(ia["add_files"])
        g.add_smalls([ia["add_folder"], ia["remove_page"], ia["single"]])
        g = p.add_group("名刺の枠")
        g.add_large(ia["redetect"])
        g.add_large(ia["add_frame"])
        g.add_smalls([ia["delete_frame"], ia["whole"]])
        g = p.add_group("読み取り")
        g.add_large(ia["run_page"])
        g.add_large(ia["run_all"])
        g.add_large(ia["stop"])
        g = p.add_group("表示")
        g.add_smalls([aa["fit"], aa["zoom_in"], aa["zoom_out"]])
        g = p.add_group("スキャンの準備・相談")
        g.add_large(ia["backing"])
        g.add_smalls([ia["diag"]])

        p = rb.add_tab("review", "確認")
        g = p.add_group("確定")
        g.add_large(ra["confirm"])
        g.add_smalls([ra["save"], ra["delete"]])
        g = p.add_group("移動")
        g.add_smalls([ra["prev"], ra["next"]])
        g.add_widget(self.review_tab.filter, "表示する名刺")
        g = p.add_group("読み直し")
        g.add_large(ra["reocr"])
        g.add_smalls([ra["rotate"]])
        g = p.add_group("スマホ")
        g.add_large(ra["iphone"])
        g = p.add_group("重複")
        g.add_large(ra["merge"])
        g.add_smalls([ra["not_dup"]])
        g = p.add_group("表示")
        g.add_smalls([aa["fit"], ra["raw"]])

        p = rb.add_tab("list", "一覧・出力")
        g = p.add_group("名刺")
        g.add_large(la["open"])
        g.add_smalls([la["copy_email"], la["delete"]])
        g = p.add_group("絞り込み")
        g.add_widget(self.list_tab.status, "確認状態")
        g = p.add_group("連絡先")
        g.add_large(la["iphone"])
        g.add_large(la["outlook"])
        g.add_smalls([la["vcard"]])
        g = p.add_group("エクスポート")
        g.add_large(la["excel"])
        g.add_smalls([la["csv"], la["json"]])
        g = p.add_group("インポート")
        g.add_smalls([la["import_json"]])

        p = rb.add_tab("view", "表示")
        g = p.add_group("ズーム")
        g.add_large(aa["fit"])
        g.add_smalls([aa["zoom_in"], aa["zoom_out"]])
        g = p.add_group("ウィンドウ")
        g.add_smalls([aa["nav"], la["preview"], ra["raw"]])
        g = p.add_group("リボン")
        g.add_smalls([aa["collapse"]])
        g = p.add_group("ツール")
        g.add_large(aa["options"])
        g.add_smalls([aa["evaluate"], aa["data_folder"], aa["help"]])

        rb.currentChanged.connect(self._on_ribbon_tab)
        return rb

    def _build_title_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("TitleBar")
        bar.setFixedHeight(38)
        h = QHBoxLayout(bar)
        h.setContentsMargins(8, 4, 8, 4)
        # クイックアクセス ツールバー
        for key, act in (("save", self.review_tab.actions["save"]),
                         ("confirm", self.review_tab.actions["confirm"]),
                         ("excel", self.list_tab.actions["excel"])):
            b = QToolButton()
            b.setDefaultAction(act)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            b.setIconSize(QSize(18, 18))
            if key != "excel":
                b.setIcon(icon({"save": "save", "confirm": "confirm"}[key], "#FFFFFF", "#FFFFFF"))
            h.addWidget(b)
        h.addSpacing(12)
        t = QLabel(f"名刺スキャナ  <span style='color:#CFE4FA'>v{__version__}</span>")
        t.setStyleSheet("font-weight:bold;")
        h.addWidget(t)
        h.addStretch()
        self.global_search = QLineEdit()
        self.global_search.setObjectName("GlobalSearch")
        self.global_search.setPlaceholderText("検索（会社名・氏名・メール・住所…）  Ctrl+F")
        self.global_search.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.global_search.setClearButtonEnabled(True)
        self.global_search.returnPressed.connect(self._global_search)
        self.global_search.textEdited.connect(self._global_search_live)
        h.addWidget(self.global_search)
        a = make_action(self, "検索", None, lambda: (self.global_search.setFocus(), self.global_search.selectAll()), "Ctrl+F")
        self.addAction(a)
        h.addStretch()
        b = QToolButton()
        b.setIcon(icon("help", "#FFFFFF", "#FFFFFF"))
        b.setToolTip("使い方 (F1)")
        b.clicked.connect(self.show_help)
        h.addWidget(b)
        return bar

    def _build_status_bar(self):
        sb = self.statusBar()
        self.sb_counts = QLabel()
        sb.addWidget(self.sb_counts)
        self.sb_msg = QLabel()
        sb.addWidget(self.sb_msg, 1)
        self.sb_progress = QProgressBar()
        self.sb_progress.setFixedWidth(180)
        self.sb_progress.setTextVisible(False)
        self.sb_progress.setVisible(False)
        sb.addPermanentWidget(self.sb_progress)
        self.sb_engine = QLabel()
        sb.addPermanentWidget(self.sb_engine)
        self.zoom_out_btn = QToolButton()
        self.zoom_out_btn.setText("－")
        self.zoom_out_btn.clicked.connect(lambda: self._zoom(0.8))
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(5, 400)
        self.zoom_slider.setFixedWidth(130)
        self.zoom_slider.valueChanged.connect(self._on_slider)
        self.zoom_in_btn = QToolButton()
        self.zoom_in_btn.setText("＋")
        self.zoom_in_btn.clicked.connect(lambda: self._zoom(1.25))
        self.zoom_label = QLabel("100%")
        self.zoom_label.setFixedWidth(44)
        for w in (self.zoom_out_btn, self.zoom_slider, self.zoom_in_btn, self.zoom_label):
            sb.addPermanentWidget(w)

    # =============== ファイル画面（バックステージ） ===============
    def _build_backstage(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        navw = QWidget()
        navw.setObjectName("BackstageNav")
        navw.setFixedWidth(200)
        nv = QVBoxLayout(navw)
        nv.setContentsMargins(0, 10, 0, 10)
        nv.setSpacing(0)
        self.bs_pages = QStackedWidget()
        self.bs_pages.setObjectName("BackstageBody")

        def nav_btn(text, icon_name, fn):
            b = QToolButton()
            b.setText("  " + text)
            b.setIcon(icon(icon_name, "#FFFFFF", "#FFFFFF"))
            b.setIconSize(QSize(20, 20))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            b.clicked.connect(fn)
            nv.addWidget(b)
            return b

        nav_btn("戻る", "back", self.close_backstage)
        nv.addSpacing(10)
        nav_btn("情報", "info", lambda: self._bs_show(0))
        nav_btn("取り込む", "add_file", lambda: (self.close_backstage(), self.show_module("import"),
                                               self.import_tab.add_files()))
        nav_btn("エクスポート", "excel", lambda: self._bs_show(1))
        nv.addStretch()
        nav_btn("オプション", "settings", lambda: (self.close_backstage(), self.open_settings()))
        nav_btn("使い方", "help", lambda: (self.close_backstage(), self.show_help()))
        nav_btn("終了", "exit", self.close)

        # 情報ページ
        info = QWidget()
        iv = QVBoxLayout(info)
        iv.setContentsMargins(40, 10, 40, 20)
        t = QLabel("情報")
        t.setObjectName("BackstageTitle")
        iv.addWidget(t)
        self.bs_info = QLabel()
        self.bs_info.setTextFormat(Qt.TextFormat.RichText)
        self.bs_info.setWordWrap(True)
        self.bs_info.setAlignment(Qt.AlignmentFlag.AlignTop)
        iv.addWidget(self.bs_info)
        row = QHBoxLayout()
        for text, ic, fn in (("データフォルダーを開く", "folder_open", lambda: _open_folder(self.cfg.data_path())),
                             ("辞書を取り込む", "dictionary", lambda: (self.close_backstage(), self.open_settings("辞書")))):
            row.addWidget(self._tile(text, "", ic, fn))
        row.addStretch()
        iv.addLayout(row)
        iv.addStretch()
        self.bs_pages.addWidget(info)

        # エクスポートページ
        ex = QWidget()
        ev = QVBoxLayout(ex)
        ev.setContentsMargins(40, 10, 40, 20)
        t = QLabel("エクスポート")
        t.setObjectName("BackstageTitle")
        ev.addWidget(t)
        sub = QLabel("［一覧・出力］で選択した行、未選択なら表示中の全件を出力します。")
        sub.setObjectName("PaneSub")
        ev.addWidget(sub)
        grid = QGridLayout()
        grid.setSpacing(12)
        grid.setAlignment(Qt.AlignmentFlag.AlignLeft)
        la = self.list_tab.actions
        tiles = [("Outlook 取り込み用 CSV", "Outlookの［連絡先のインポート］で取り込めます（新しい/クラシック両対応）",
                  "outlook", la["outlook"]),
                 ("Excel ブック (.xlsx)", "要確認のセルを色付け・補正内容をコメントに記載", "excel", la["excel"]),
                 ("Outlook 連絡先 (.vcf)", "Outlook・スマートフォンの連絡先に取り込めます", "vcard", la["vcard"]),
                 ("CSV (.csv)", "他のシステムへの取り込み用（UTF-8 BOM付き）", "csv", la["csv"]),
                 ("JSON (.json)", "補正履歴・OCR結果も含む完全なバックアップ", "json", la["json"]),
                 ("JSON を取り込む", "バックアップから復元・別PCから移行", "import", la["import_json"])]
        for i, (title, desc, ic, act) in enumerate(tiles):
            grid.addWidget(self._tile(title, desc, ic, lambda a=act: (self.close_backstage(),
                                                                      self.show_module("list"), a.trigger())),
                           i // 2, i % 2)
        grid.setColumnStretch(2, 1)
        ev.addLayout(grid)
        ev.addStretch()
        self.bs_pages.addWidget(ex)

        h.addWidget(navw)
        h.addWidget(self.bs_pages, 1)
        return w

    def _tile(self, title: str, desc: str, icon_name: str, fn) -> QToolButton:
        b = QToolButton()
        b.setObjectName("Tile")
        b.setText(f"{title}\n{desc}" if desc else title)
        b.setIcon(icon(icon_name))
        b.setIconSize(QSize(36, 36))
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setMinimumSize(360, 70)
        b.clicked.connect(fn)
        return b

    def _bs_show(self, i: int):
        self.bs_pages.setCurrentIndex(i)
        if i == 0:
            self._refresh_info()

    def _refresh_info(self):
        pd, cd = PostalDict(self.cfg.postal_db_path()), CorpDict(self.cfg.corp_db_path())
        pn = pd.con.execute("SELECT count(*) FROM postal").fetchone()[0] if pd.ok else 0
        ok, why = (self.pipeline().primary.available() if self.pipeline().primary else (False, "未設定"))
        self.bs_info.setText(f"""
<table cellpadding='6'>
<tr><td><b>登録件数</b></td><td>{self.db.count():,} 件（未確認 {self.db.count(REVIEW_PENDING):,} 件）</td></tr>
<tr><td><b>OCRエンジン</b></td><td>{self.cfg.ocr_engine} {'<span style="color:#107C10">● 使用可能</span>' if ok else '<span style="color:#C50F1F">● ' + why + '</span>'}</td></tr>
<tr><td><b>郵便番号辞書</b></td><td>{f'{pn:,} 件' if pn else '<span style="color:#C50F1F">未取込</span>（住所の補正が弱くなります）'}</td></tr>
<tr><td><b>法人番号辞書</b></td><td>{f'{cd.count():,} 件' if cd.ok else '<span style="color:#C50F1F">未取込</span>（会社名の補正が弱くなります）'}</td></tr>
<tr><td><b>データの保存先</b></td><td>{self.cfg.data_path()}</td></tr>
<tr><td><b>個人情報</b></td><td>すべての処理はこのPC内で行い、外部への通信はしません。<br>
名刺画像とデータは上記フォルダーにのみ保存されます。</td></tr>
</table>""")

    def open_backstage(self):
        self._bs_show(0)
        self.root.setCurrentWidget(self.backstage)

    def close_backstage(self):
        self.root.setCurrentIndex(0)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape and self.root.currentWidget() is self.backstage:
            self.close_backstage()
            return
        super().keyPressEvent(e)

    # =============== モジュール切替 ===============
    def show_module(self, key: str):
        if key not in MODULES:
            return
        self._module = key
        self.views.setCurrentWidget({"import": self.import_tab, "review": self.review_tab,
                                     "list": self.list_tab}[key])
        self.nav.set_current(key)
        if self.ribbon.current() in MODULES and self.ribbon.current() != key:
            self.ribbon.set_current(key)
        if key == "list":
            self.list_tab.reload()
        self._on_zoom_changed(self._current_view().zoom_percent() if self._current_view() else 100)

    def _on_ribbon_tab(self, key: str):
        if key in MODULES and key != self._module:
            self.show_module(key)

    def _current_view(self):
        return {"import": self.import_tab.view, "review": self.review_tab.view}.get(self._module)

    # =============== ズーム ===============
    def _zoom(self, f: float):
        v = self._current_view()
        if v:
            v.zoom_by(f)

    def _fit(self):
        v = self._current_view()
        if v:
            v.fit()

    def _on_zoom_changed(self, pct: int):
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(max(5, min(400, pct)))
        self.zoom_slider.blockSignals(False)
        self.zoom_label.setText(f"{pct}%")
        has = self._current_view() is not None
        for w in (self.zoom_slider, self.zoom_in_btn, self.zoom_out_btn):
            w.setEnabled(has)

    def _on_slider(self, v: int):
        cv = self._current_view()
        if cv:
            cv.set_zoom_percent(v)

    # =============== 検索 ===============
    def _global_search(self):
        self.list_tab.search.setText(self.global_search.text())
        self.show_module("list")

    def _global_search_live(self, text: str):
        if self._module == "list":
            self.list_tab.search.setText(text)

    # =============== パイプライン ===============
    def pipeline(self) -> Pipeline:
        if self._pipeline is None:
            self._pipeline = Pipeline(self.cfg, self.db)
        return self._pipeline

    def reset_pipeline(self, close_only: bool = False):
        if self._pipeline is not None:
            for d in (self._pipeline.postal, self._pipeline.corp):
                if d.con:
                    d.con.close()
        self._pipeline = None
        self._refresh_counts()

    def open_settings(self, page: str | None = None):
        d = SettingsDialog(self)
        if page:
            d.open_page(page)
        d.exec()

    def show_eval(self):
        from PySide6.QtWidgets import QDialog, QPlainTextEdit
        from PySide6.QtGui import QFont
        from ..evaluate import evaluate, samples_from_records
        samples = samples_from_records(self.db.list())
        if not samples:
            QMessageBox.information(self, "精度レポート",
                                    "確認済みの名刺がありません。確認画面で確認済にした名刺が正解データになります。")
            return
        p = self.pipeline()
        r = evaluate(samples, self.cfg, p.postal, p.corp)
        d = QDialog(self)
        d.setWindowTitle(f"精度レポート（確認済み {len(samples)} 枚）")
        t = QPlainTextEdit(r.report())
        t.setReadOnly(True)
        t.setFont(QFont(theme.mono_font_family(), 10))
        QVBoxLayout(d).addWidget(t)
        d.resize(720, 560)
        d.exec()

    def show_help(self):
        QMessageBox.information(self, "使い方", HELP)

    # =============== 状態表示 ===============
    def set_busy(self, on: bool):
        if on:
            QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
        else:
            QApplication.restoreOverrideCursor()
        self.import_tab.update_actions()

    def notify(self, msg: str):
        self.sb_msg.setText(msg)

    def show_progress(self, done: int, total: int, msg: str):
        self.sb_progress.setVisible(True)
        self.sb_progress.setMaximum(max(total, 1))
        self.sb_progress.setValue(done)
        self.sb_msg.setText(msg)

    def hide_progress(self):
        self.sb_progress.setVisible(False)

    def _after_ocr(self, ids):
        self._refresh_counts()
        self.review_tab.filter.setCurrentIndex(0)
        self.review_tab.reload(select_id=ids[0] if ids else None)
        self.list_tab.reload()
        if ids:
            self.show_module("review")

    def _open_in_review(self, rec_id: int):
        self.show_module("review")
        self.review_tab.open_record(rec_id)

    def _refresh_counts(self):
        pending = self.db.count(REVIEW_PENDING)
        self.nav.set_text("review", f"確認\n({pending})" if pending else "確認")
        self.sb_counts.setText(f"登録 {self.db.count():,} 件　未確認 {pending:,} 件")
        eng = {"windows": "Windows OCR", "tesseract": "Tesseract", "paddle": "PaddleOCR"}.get(
            self.cfg.ocr_engine, self.cfg.ocr_engine)
        self.sb_engine.setText(f"OCR: {eng}　🔒 オフライン")

    def closeEvent(self, e):
        w = self.import_tab.worker
        if w and w.isRunning():
            if QMessageBox.question(self, "終了", "OCR処理中です。中止して終了しますか？") \
                    != QMessageBox.StandardButton.Yes:
                e.ignore()
                return
            w.stop()
            w.wait(5000)
        self.cfg.extra["window_geometry"] = bytes(self.saveGeometry().toBase64()).decode()
        self.cfg.save()
        self.db.close()
        super().closeEvent(e)
