"""Office（Microsoft 365）風のライトテーマ。色はここだけで管理する。"""
from __future__ import annotations

ACCENT = "#0F6CBD"        # 強調色（リボンの選択タブ・ボタン）
ACCENT_DARK = "#0C5AA0"
ACCENT_LIGHT = "#EBF3FC"
TITLE_BG = "#0F6CBD"      # 上部タイトル帯
RIBBON_BG = "#F5F5F5"
PANE_BG = "#FAFAFA"
BORDER = "#E0E0E0"
TEXT = "#242424"
TEXT_SUB = "#616161"
HOVER = "#E6E6E6"
PRESSED = "#D1D1D1"
CHECKED = "#D4E4F7"

STYLE = f"""
* {{ color: {TEXT}; }}
QMainWindow, QDialog {{ background: #FFFFFF; }}

/* ---- タイトル帯 ---- */
#TitleBar {{ background: {TITLE_BG}; }}
#TitleBar QLabel {{ color: white; }}
#TitleBar QToolButton {{ border: none; border-radius: 4px; padding: 3px; background: transparent; }}
#TitleBar QToolButton:hover {{ background: rgba(255,255,255,0.18); }}
#GlobalSearch {{ background: rgba(255,255,255,0.92); border: 1px solid rgba(255,255,255,0.6);
                 border-radius: 4px; padding: 3px 8px; color: {TEXT}; min-width: 360px; }}
#GlobalSearch:focus {{ background: white; border: 1px solid white; }}

/* ---- リボン ---- */
#RibbonTabRow {{ background: {RIBBON_BG}; }}
#FileButton {{ background: {ACCENT}; color: white; border: none; padding: 5px 16px;
               border-radius: 0px; font-weight: bold; }}
#FileButton:hover {{ background: {ACCENT_DARK}; }}
QToolButton#RibbonTab {{ border: none; padding: 5px 12px; background: transparent; color: {TEXT}; }}
QToolButton#RibbonTab:hover {{ background: {HOVER}; }}
QToolButton#RibbonTab:checked {{ color: {ACCENT}; font-weight: bold;
                                 border-bottom: 3px solid {ACCENT}; }}
#RibbonBody {{ background: {RIBBON_BG}; border-bottom: 1px solid {BORDER}; }}
#RibbonGroup {{ background: transparent; }}
#RibbonGroupTitle {{ color: {TEXT_SUB}; font-size: 8pt; }}
#RibbonSep {{ background: {BORDER}; }}
QToolButton#RibbonLarge {{ border: 1px solid transparent; border-radius: 4px; padding: 2px 4px; }}
QToolButton#RibbonSmall {{ border: 1px solid transparent; border-radius: 4px; padding: 1px 6px;
                           text-align: left; }}
QToolButton#RibbonLarge:hover, QToolButton#RibbonSmall:hover {{ background: {HOVER}; }}
QToolButton#RibbonLarge:pressed, QToolButton#RibbonSmall:pressed {{ background: {PRESSED}; }}
QToolButton#RibbonLarge:checked, QToolButton#RibbonSmall:checked {{ background: {CHECKED};
                                                                    border: 1px solid #A9C6EA; }}
#RibbonBody QComboBox, #RibbonBody QLineEdit {{ min-height: 22px; }}

/* ---- 左ナビ（Outlookのモジュール切替） ---- */
#NavRail {{ background: {PANE_BG}; border-right: 1px solid {BORDER}; }}
QToolButton#NavButton {{ border: none; border-left: 3px solid transparent; padding: 8px 2px;
                         color: {TEXT_SUB}; font-size: 8pt; }}
QToolButton#NavButton:hover {{ background: {HOVER}; }}
QToolButton#NavButton:checked {{ border-left: 3px solid {ACCENT}; background: {ACCENT_LIGHT};
                                 color: {ACCENT}; font-weight: bold; }}

/* ---- ペイン見出し ---- */
#PaneHeader {{ font-size: 11pt; font-weight: bold; padding: 6px 2px 2px 2px; }}
#PaneSub {{ color: {TEXT_SUB}; }}

/* ---- メッセージバー（Office の黄色い帯） ---- */
#MessageBar {{ background: #FFF4CE; border: 1px solid #F1D88C; border-radius: 2px; }}
#MessageBarInfo {{ background: {ACCENT_LIGHT}; border: 1px solid #B4D0F0; border-radius: 2px; }}

/* ---- 一般部品 ---- */
QPushButton {{ background: white; border: 1px solid #D1D1D1; border-radius: 4px; padding: 4px 12px; }}
QPushButton:hover {{ background: {HOVER}; }}
QPushButton:default, QPushButton#Primary {{ background: {ACCENT}; color: white; border: 1px solid {ACCENT}; }}
QPushButton:default:hover, QPushButton#Primary:hover {{ background: {ACCENT_DARK}; }}
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: white; border: 1px solid #D1D1D1; border-bottom: 1px solid #8A8A8A;
    border-radius: 3px; padding: 2px 5px; }}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border-bottom: 2px solid {ACCENT}; }}
QListWidget {{ border: none; background: {PANE_BG}; outline: 0; }}
QListWidget::item {{ padding: 6px 8px; border-bottom: 1px solid #EFEFEF; }}
QListWidget::item:selected {{ background: {CHECKED}; color: {TEXT}; border-left: 3px solid {ACCENT}; }}
QListWidget::item:hover {{ background: #F0F0F0; }}
QSplitter::handle {{ background: {BORDER}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QScrollArea {{ border: none; }}

/* ---- Excel風の表 ---- */
QTableWidget {{ gridline-color: #E1E1E1; border: none; selection-background-color: {CHECKED};
               selection-color: {TEXT}; alternate-background-color: #FAFAFA; }}
QHeaderView::section {{ background: #F3F3F3; border: none; border-right: 1px solid #E1E1E1;
                        border-bottom: 1px solid #C8C8C8; padding: 4px 6px; color: {TEXT_SUB}; }}
QTableCornerButton::section {{ background: #F3F3F3; border: none; }}

/* ---- ステータスバー ---- */
QStatusBar {{ background: {RIBBON_BG}; border-top: 1px solid {BORDER}; color: {TEXT_SUB}; }}
QStatusBar QLabel {{ color: {TEXT_SUB}; padding: 0 6px; }}
QStatusBar QToolButton {{ border: none; padding: 1px; }}
QStatusBar QToolButton:hover {{ background: {HOVER}; }}
QSlider::groove:horizontal {{ height: 2px; background: #9E9E9E; }}
QSlider::handle:horizontal {{ width: 8px; height: 14px; margin: -7px 0; background: {TEXT_SUB}; border-radius: 2px; }}
QProgressBar {{ border: 1px solid #C8C8C8; border-radius: 2px; background: white; height: 10px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT}; }}

/* ---- バックステージ（ファイル画面） ---- */
#BackstageNav {{ background: {ACCENT}; }}
#BackstageNav QToolButton {{ color: white; border: none; text-align: left; padding: 10px 18px; font-size: 10pt; }}
#BackstageNav QToolButton:hover {{ background: {ACCENT_DARK}; }}
#BackstageNav QToolButton:checked {{ background: {ACCENT_DARK}; font-weight: bold; }}
#BackstageBody {{ background: white; }}
#BackstageTitle {{ font-size: 20pt; font-weight: 300; padding: 18px 0 10px 0; }}
QToolButton#Tile {{ border: 1px solid {BORDER}; border-radius: 6px; padding: 10px; background: white;
                    text-align: left; }}
QToolButton#Tile:hover {{ background: {ACCENT_LIGHT}; border-color: #B4D0F0; }}

/* ---- オプション画面 ---- */
#OptionsNav {{ background: {PANE_BG}; border-right: 1px solid {BORDER}; }}
#OptionsNav::item {{ padding: 8px 12px; border: none; }}
#OptionsNav::item:selected {{ background: {CHECKED}; border-left: 3px solid {ACCENT}; }}
QGroupBox {{ border: none; border-top: 1px solid {BORDER}; margin-top: 18px; padding-top: 10px; font-weight: bold; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 0px; padding: 0 4px 0 0; }}
QToolTip {{ background: white; color: {TEXT}; border: 1px solid #C8C8C8; padding: 4px; }}
"""


def ui_font_family() -> str:
    import sys
    if sys.platform == "win32":
        return "Yu Gothic UI"
    if sys.platform == "darwin":
        return "Hiragino Sans"
    return "Noto Sans CJK JP"


def mono_font_family() -> str:
    import sys
    return {"win32": "MS Gothic", "darwin": "Osaka"}.get(sys.platform, "Noto Sans Mono CJK JP")
