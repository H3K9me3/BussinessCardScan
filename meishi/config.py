"""アプリ設定。data/config.json に保存する。

データ一式（DB・名刺画像・辞書・設定）は既定でアプリと同じフォルダの data/ に置く
（ポータブル運用。社内の共有PCでも持ち運び・削除が容易）。
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, asdict, field
from pathlib import Path


def app_root() -> Path:
    """アプリのルート。PyInstaller でexe化した場合は exe のあるフォルダ。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def default_data_dir() -> Path:
    env = os.environ.get("MEISHI_DATA_DIR")
    return Path(env) if env else app_root() / "data"


@dataclass
class AppConfig:
    # OCR
    ocr_engine: str = "rapidocr"                # 推奨。無ければ Windows標準OCR（設定画面で切替）
    ocr_secondary_engine: str = "none"         # 2つ目のエンジン（突き合わせ用）
    tesseract_cmd: str = ""                    # 空なら PATH から探す
    tesseract_lang: str = "jpn+eng"
    orientation_mode: str = "auto4"            # auto4 / auto2 / none
    ocr_target_width: int = 2000               # OCR前に名刺画像をこの幅に拡大
    enhance_contrast: bool = True
    reocr_unread: bool = True                  # 読み飛ばされた領域を拡大して読み直す
    refine_lines: bool = True                  # 1行ずつ切り出して読み直し、良い方を採用（高精度・少し遅い）

    # 切り出し
    card_min_area_ratio: float = 0.002         # スキャン面積に対する名刺の最小面積比（A3対応で小さめ）
    card_max_area_ratio: float = 0.6
    keep_original_scans: bool = False          # 取込元スキャン画像も保存するか

    # 補正・判定
    review_threshold: float = 0.80             # これ未満の信頼度は「要確認」
    company_auto_fix_score: float = 92.0       # 法人辞書との一致度がこれ以上なら自動置換
    company_suggest_score: float = 78.0        # これ以上なら候補として提示
    address_auto_fix_score: float = 85.0

    # パス（data_dir からの相対でも可）
    data_dir: str = ""
    last_open_dir: str = ""

    # Excel出力
    excel_highlight_review: bool = True        # 要確認セルを色付けする

    extra: dict = field(default_factory=dict)

    # ---- パス解決 ----
    def data_path(self) -> Path:
        p = Path(self.data_dir) if self.data_dir else default_data_dir()
        p.mkdir(parents=True, exist_ok=True)
        return p

    def db_path(self) -> Path:
        return self.data_path() / "meishi.db"

    def images_dir(self) -> Path:
        p = self.data_path() / "images"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def scans_dir(self) -> Path:
        p = self.data_path() / "scans"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def dict_dir(self) -> Path:
        p = self.data_path() / "dict"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def postal_db_path(self) -> Path:
        return self.dict_dir() / "postal.db"

    def corp_db_path(self) -> Path:
        return self.dict_dir() / "corp.db"

    def log_dir(self) -> Path:
        p = self.data_path() / "logs"
        p.mkdir(parents=True, exist_ok=True)
        return p

    # ---- 保存・読込 ----
    @staticmethod
    def config_file() -> Path:
        d = default_data_dir()
        d.mkdir(parents=True, exist_ok=True)
        return d / "config.json"

    @classmethod
    def load(cls) -> "AppConfig":
        f = cls.config_file()
        cfg = cls()
        if f.exists():
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                for k, v in data.items():
                    if hasattr(cfg, k):
                        setattr(cfg, k, v)
            except Exception:
                pass
        return cfg

    def save(self) -> None:
        self.config_file().write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
