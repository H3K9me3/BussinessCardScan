"""名刺スキャナ 起動スクリプト。  python main.py"""
from __future__ import annotations

import logging
import logging.handlers
import sys

from meishi.config import AppConfig


def setup_logging():
    # ログには処理件数やエラーのみを出し、名刺の内容（個人情報）は出さない方針
    log_dir = AppConfig.load().log_dir()
    h = logging.handlers.RotatingFileHandler(log_dir / "app.log", maxBytes=1_000_000,
                                             backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[h])


def main():
    setup_logging()
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication
    from meishi.ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("MeishiScanner")
    from meishi.ui.theme import ui_font_family
    app.setFont(QFont(ui_font_family(), 13 if sys.platform == "darwin" else 9))   # macOS は既定の文字が小さめ
    app.setStyle("Fusion")
    # Qt標準ダイアログ（はい/いいえ、ファイル選択など）を日本語にする
    from PySide6.QtCore import QTranslator, QLibraryInfo, QLocale
    tr = QTranslator(app)
    if tr.load(QLocale(QLocale.Language.Japanese), "qtbase", "_",
               QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(tr)
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
