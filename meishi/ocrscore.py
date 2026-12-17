"""OCR結果の「もっともらしさ」の点数。同じ行を別条件で読み直したとき、どちらを採用するかに使う。

Windows OCR は信頼度を返さないので、文字の種類と名刺らしいパターンで判定する:
  + 日本語・英数字・名刺で普通に使う記号    + 書式が成り立つ（メール・電話・郵便番号・URL・法人格・都道府県・役職…）
  − 名刺にまず出ない記号（「」|#※□■ など）  − 日本語の間に1文字だけ挟まった英字（「テストT物流」）
"""
from __future__ import annotations

import re
import unicodedata

OK_PUNCT = set(" -.@:/()〒,&'+_・ー〜、。（）：－‐")
BAD_CHARS = set("「」『』|｜#＃※□■◆◇○●△▲▽▼☆★~^`{}[]<>\\¥$%=;!?*")
_PATTERNS = [
    re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"),
    re.compile(r"0\d{1,4}-\d{1,4}-\d{3,4}"),
    re.compile(r"\d{3}-\d{4}"),
    re.compile(r"(www\.|https?://)[\w.-]+\.\w+", re.I),
    re.compile(r"株式会社|有限会社|合同会社|Co\.,? ?Ltd|Corporation|Inc\.", re.I),
    re.compile(r"^(北海道|東京都|大阪府|京都府|.{2,3}県)"),
    re.compile(r"(部長|課長|係長|主任|主査|取締役|社長|マネージャー|エンジニア|Manager|Engineer)"),
    re.compile(r"(本部|事業部|部|課|室|グループ|センター)$"),
]


def _is_cjk(c: str) -> bool:
    return "\u3040" <= c <= "\u30ff" or "\u4e00" <= c <= "\u9fff" or "\u3400" <= c <= "\u4dbf" or c in "々〆"


def score(text: str) -> float:
    t = unicodedata.normalize("NFKC", text or "").strip()
    if not t:
        return -1.0
    good = bad = 0.0
    for c in t:
        if c == " ":
            continue
        if _is_cjk(c) or c.isascii() and c.isalnum() or c in OK_PUNCT:
            good += 1
        elif c in BAD_CHARS or unicodedata.category(c).startswith(("S", "C")):
            bad += 1
        else:
            bad += 0.5
    # 日本語の間に挟まった英字1文字（「テス卜」の卜が T と読まれた等）
    bad += len(re.findall(r"(?<=[\u3040-\u9fff])[A-Za-z](?=[\u3040-\u9fff])", t))
    # ※ 日本語どうしの間の空白は減点しない（氏名の姓名の区切りと区別できないため。会社名などの余分な空白は補正側で詰める）
    # 単独で浮いた1文字の断片（「ta 「0」の「0」など）
    bad += 0.5 * len(re.findall(r"(?<!\S)[^\s\u3040-\u9fff](?!\S)", t))
    hits = sum(1 for p in _PATTERNS if p.search(t.replace(" ", "")) or p.search(t))
    return good - 3 * bad + 4 * hits


def has_suspicious_chars(text: str) -> bool:
    """OCR誤認識の兆候（記号化け・日本語に挟まった1英字など）を含むか判定する。"""
    t = unicodedata.normalize("NFKC", text or "").strip()
    if not t:
        return False
    if any(c in BAD_CHARS for c in t):
        return True
    if re.search(r"(?<=[\u3040-\u9fff])[A-Za-z](?=[\u3040-\u9fff])", t):
        return True
    return False


def card_orientation_score(lines) -> float:
    """名刺全体の向き候補（0/90/180/270°）に対する総合スコア。
    文字種妥当性・名刺パターン命中・平均信頼度・横書きbbox比率を統合して評価する。"""
    if not lines:
        return 0.0
    total = 0.0
    confs = []
    for l in lines:
        t = unicodedata.normalize("NFKC", l.text or "").strip()
        if not t:
            continue
        c = l.confidence if l.confidence is not None else 0.85
        confs.append(c)
        line_sc = score(t) * c
        # 名刺の強い構造手がかり（メール・郵便番号・電話・法人格）に重み付け
        ns = t.replace(" ", "")
        if _PATTERNS[0].search(ns):
            line_sc += 18.0
        if _PATTERNS[1].search(ns) or _PATTERNS[2].search(ns):
            line_sc += 8.0
        if _PATTERNS[4].search(ns):
            line_sc += 12.0
        # 2文字以上で縦長bbox（90°/270°横倒し状態）の行は大きく減点し、正立横書きを優先させる
        if len(t) >= 2 and l.bbox[2] > 0 and l.bbox[3] > l.bbox[2] * 1.3:
            line_sc *= 0.25
        total += line_sc
    avg_conf = (sum(confs) / len(confs)) if confs else 0.0
    return total * (0.7 + 0.3 * avg_conf)

