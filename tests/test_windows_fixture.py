"""Windows OCR 実機の出力（架空名刺6枚）による回帰テスト。

tests/fixtures/windows_ocr_dark_bg.json は、ユーザーの社用PCで Windows.Media.Ocr が実際に返した行データ。
正解は make_samples.CARDS。補正ルールを変えたら、ここで改善・悪化を確認する。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from make_samples import CARDS  # noqa: E402
from meishi.config import AppConfig  # noqa: E402
from meishi.dictionaries import build_postal_db, build_corp_db, PostalDict, CorpDict  # noqa: E402
from meishi.evaluate import evaluate  # noqa: E402
from meishi.models import OcrLine  # noqa: E402

SAMPLES = ROOT / "tests" / "samples"


def _truth(i, c):
    t = {"company": c["company"], "department": c["dept"], "title": c["title"], "name": c["name"],
         "name_kana": c["kana"],   # 名刺に無いカナも、漢字・英字・メールから推定して入る
         "name_en": c["en"], "zip": c["zip"],
         "address": c["addr"], "email": c["email"], "url": c["url"]}
    for k in ("tel", "fax", "mobile"):
        if c.get(k):
            t[k] = re.sub(r"^[A-Z]+\s*", "", c[k])
    return t


def _samples():
    d = json.loads((ROOT / "tests" / "fixtures" / "windows_ocr_dark_bg.json").read_text(encoding="utf-8"))
    out = []
    for card in d["cards"]:
        lines = [OcrLine.from_dict(x) for x in card["ocr_lines"]]
        digits = re.sub(r"\D", "", " ".join(l.text for l in lines))
        i, c = next((i, c) for i, c in enumerate(CARDS) if c["tel"].split()[-1].replace("-", "") in digits)
        out.append((card["id"], lines, _truth(i, c)))
    return out


def test_windows_ocr_regression(tmp_path):
    cfg = AppConfig()
    cfg.data_dir = str(tmp_path)
    if not (SAMPLES / "KEN_ALL_sample.csv").exists():
        import subprocess
        subprocess.check_call([sys.executable, str(ROOT / "tests" / "make_samples.py")], cwd=ROOT)
    build_postal_db(cfg.postal_db_path(), [SAMPLES / "KEN_ALL_sample.csv"])
    build_corp_db(cfg.corp_db_path(), [SAMPLES / "corp_sample.csv"])

    # 辞書なし: 「部長」はOCRが読み飛ばした（画像からの再読み取りで補う）。会社名の先頭欠けは要確認で検出される
    r = evaluate(_samples(), cfg)
    print(r.report())
    misses = {(c, k) for c, k, *_ in r.silent_wrong}
    assert misses <= {(4, "title")}, r.report()

    # 辞書あり: 会社名の先頭欠け（ー化学→ダミー化学）も法人番号辞書で直る
    r2 = evaluate(_samples(), cfg, PostalDict(cfg.postal_db_path()), CorpDict(cfg.corp_db_path()))
    assert sum(r2.correct.values()) >= sum(r2.total.values()) - 1, r2.report()
