"""文字の正規化と、OCRで起きやすい誤認識の文脈補正。

各関数は (補正後文字列, 変更内容の説明リスト) を返す。説明は確認画面のツールチップに出る。
ルールを足すときは、どの文脈（数字・英字・カナ・漢字）で何を何に置き換えるかを
ここのテーブルに追加するだけでよい。
"""
from __future__ import annotations

import re
import unicodedata

# ---------- 基本正規化 ----------
DASHES = "‐‑‒–—―−ｰ－﹣⁻₋ー一"  # 数字の文脈ではすべてハイフン扱い


def nfkc(s: str) -> str:
    """全角英数→半角、半角カナ→全角カナ、㈱→(株) など。"""
    return unicodedata.normalize("NFKC", s or "")


def squash_spaces(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def is_kana(ch: str) -> bool:
    return "\u30a0" <= ch <= "\u30ff" or "\u3040" <= ch <= "\u309f"


def is_katakana(ch: str) -> bool:
    return "\u30a1" <= ch <= "\u30fa" or ch == "ー"


def is_kanji(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff" or "\u3400" <= ch <= "\u4dbf" or ch in "々〆"


def is_cjk(ch: str) -> bool:
    return is_kana(ch) or is_kanji(ch)


# ---------- 数字の文脈（電話・郵便番号・番地） ----------
DIGIT_CONFUSIONS = {
    "O": "0", "o": "0", "D": "0", "Q": "0", "〇": "0", "○": "0", "◯": "0",
    "l": "1", "I": "1", "|": "1", "i": "1", "!": "1", "丨": "1",
    "Z": "2", "z": "2",
    "S": "5", "s": "5",
    "b": "6", "G": "6",
    "B": "8",
    "g": "9", "q": "9",
}


def fix_digits(s: str) -> tuple[str, list[str]]:
    """数字列（電話番号等）として読むべき文字列の誤認識を直す。
    数字かハイフンに挟まれている英字だけを置換し、ラベル（TEL等）は壊さない。"""
    s0 = nfkc(s)
    s1 = "".join("-" if c in DASHES else c for c in s0)
    chars = list(s1)
    changed = []
    for i, c in enumerate(chars):
        if c in DIGIT_CONFUSIONS:
            left = chars[i - 1] if i > 0 else ""
            right = chars[i + 1] if i + 1 < len(chars) else ""
            if (left.isdigit() or left == "-") and (right.isdigit() or right in "-" or right == "") \
                    or (left in "( " or left == "") and right.isdigit():
                changed.append(f"{c}→{DIGIT_CONFUSIONS[c]}")
                chars[i] = DIGIT_CONFUSIONS[c]
    out = "".join(chars)
    msgs = []
    if out != s0 and changed:
        msgs.append("数字の誤認識を補正: " + ", ".join(dict.fromkeys(changed)))
    return out, msgs


# ---------- カナ⇔漢字の取り違え ----------
# (カタカナ, 漢字) の形が似ているペア
KANA_KANJI_PAIRS = [
    ("カ", "力"), ("エ", "工"), ("ロ", "口"), ("タ", "夕"), ("ニ", "二"),
    ("ハ", "八"), ("ト", "卜"), ("ー", "一"), ("ヘ", "へ"), ("オ", "才"),
    ("チ", "千"), ("サ", "廾"),
]
KANA_TO_KANJI = {k: j for k, j in KANA_KANJI_PAIRS if k not in "ヘ"}
KANJI_TO_KANA = {j: k for k, j in KANA_KANJI_PAIRS}
KANJI_TO_KANA["へ"] = "ヘ"  # ひらがな「へ」→カタカナ「ヘ」


def fix_kana_kanji(s: str) -> tuple[str, list[str]]:
    """前後の文字種から、カタカナと漢字の取り違えを直す。
    例: 「加エ」→「加工」、「協カ」→「協力」、「ハ王子」→「八王子」、「セ一ルス」→「セールス」"""
    chars = list(s)
    changed = []
    n = len(chars)
    for i, c in enumerate(chars):
        left = chars[i - 1] if i > 0 else ""
        right = chars[i + 1] if i + 1 < n else ""
        if c in KANJI_TO_KANA:
            # 両隣（片側が端なら片側）がカタカナなら → カタカナ
            nb = [x for x in (left, right) if x and not x.isspace()]
            if nb and all(is_katakana(x) for x in nb):
                chars[i] = KANJI_TO_KANA[c]
                changed.append(f"{c}→{chars[i]}")
        elif c in KANA_TO_KANJI and c != "ー":
            nb = [x for x in (left, right) if x and not x.isspace()]
            special = (c == "ニ" and (left == "第" or right in ("丁", "番", "号", "階")))
            if special or (len(nb) == 2 and all(is_kanji(x) for x in nb)):
                chars[i] = KANA_TO_KANJI[c]
                changed.append(f"{c}→{chars[i]}")
    out = "".join(chars)
    return out, (["カナ/漢字の取り違えを補正: " + ", ".join(changed)] if changed else [])


# ---------- メール・URL の文脈 ----------
AT_VARIANTS = ["＠", "(at)", "[at]", "(a)", " at ", "©", "®", "◎"]
TLD_FIXES = [
    (r"\.co\.(?:ip|jo|j0|lp|iP)$", ".co.jp"),
    (r"\.(?:ne|or|ac|go|ed|lg)\.(?:ip|jo|lp)$", None),  # 下で個別処理
    (r"\.(?:ip|jo|lp)$", ".jp"),
    (r"\.(?:corn|c0m|con|cam|eom)$", ".com"),
    (r"\.(?:nel|ner)$", ".net"),
    (r"\.(?:0rg|ong)$", ".org"),
    (r"\.c0\.jp$", ".co.jp"),
]
VALID_TLDS = {"jp", "com", "net", "org", "biz", "info", "co", "io", "de", "uk", "us",
              "cn", "kr", "tw", "fr", "it", "nl", "sg", "th", "in", "au", "ca", "eu",
              "tech", "dev", "global", "asia", "tokyo"}
JP_SLD = {"co", "ne", "or", "ac", "go", "ed", "lg", "gr", "ad"}


def fix_email(s: str) -> tuple[str, list[str]]:
    msgs = []
    t = nfkc(s)
    t = re.sub(r"^(?:e-?mail|mail|メール|e)\s*[:：.]?\s*", "", t, flags=re.I)
    orig = t
    for v in AT_VARIANTS:
        if v in t:
            t = t.replace(v, "@")
    t = t.replace(" ", "").replace("，", ".").replace(",", ".").replace("。", ".")
    t = "".join("-" if c in "‐‑–—―−ｰー" else c for c in t)
    t = t.replace("..", ".").strip(".;:")
    t = t.lower()
    if "@" in t:
        local, _, dom = t.partition("@")
        dom0 = dom
        dom = dom.replace("_", ".") if dom.count(".") == 0 else dom
        dom = re.sub(r"\.(ne|or|ac|go|ed|lg)\.(?:ip|jo|lp)$", r".\1.jp", dom)
        for pat, rep in TLD_FIXES:
            if rep:
                dom = re.sub(pat, rep, dom)
        if dom != dom0:
            msgs.append(f"ドメインを補正: {dom0}→{dom}")
        t = f"{local}@{dom}"
    if t != orig.lower().replace(" ", "") and not msgs:
        msgs.append("メール表記を正規化")
    return t, msgs


EMAIL_RE = re.compile(r"^[a-z0-9!#$%&'*+/=?^_`{|}~.-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+$")


def email_valid(s: str) -> bool:
    if not EMAIL_RE.match(s or ""):
        return False
    local, dom = s.split("@")
    if local.startswith(".") or local.endswith(".") or ".." in local:
        return False
    tld = dom.rsplit(".", 1)[-1]
    return tld in VALID_TLDS or len(tld) == 2


def fix_url(s: str) -> tuple[str, list[str]]:
    t = nfkc(s).replace(" ", "")
    t = re.sub(r"^(?:url|web|hp|ホームページ)\s*[:：]?", "", t, flags=re.I)
    t = t.replace("，", ".").replace(",", ".")
    t0 = t
    t = re.sub(r"^h?ttps?[:;]?/*", lambda m: "https://" if "s" in m.group(0) else "http://", t)
    t = t.lower() if not re.search(r"/[^/]*[A-Z]", t) else t
    host = re.sub(r"^https?://", "", t).split("/")[0]
    h2 = host
    h2 = re.sub(r"\.(ne|or|ac|go|ed|lg)\.(?:ip|jo|lp)$", r".\1.jp", h2)
    for pat, rep in TLD_FIXES:
        if rep:
            h2 = re.sub(pat, rep, h2)
    h2 = re.sub(r"^vvww\.|^wvvw\.|^wwvv\.|^ww\.", "www.", h2)
    t = t.replace(host, h2, 1)
    return t, (["URLを補正"] if t != t0 else [])


def url_host(url: str) -> str:
    h = re.sub(r"^https?://", "", url or "").split("/")[0].lower()
    return h[4:] if h.startswith("www.") else h


def registrable_domain(host: str) -> str:
    """example.co.jp / sub.example.com → example.co.jp / example.com"""
    parts = (host or "").lower().split(".")
    if len(parts) >= 3 and parts[-1] == "jp" and parts[-2] in JP_SLD:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


# ---------- 会社名の比較用キー ----------
LEGAL_FORMS = [
    "株式会社", "有限会社", "合同会社", "合資会社", "合名会社",
    "一般社団法人", "一般財団法人", "公益社団法人", "公益財団法人",
    "特定非営利活動法人", "独立行政法人", "国立研究開発法人", "国立大学法人",
    "学校法人", "医療法人社団", "医療法人財団", "医療法人", "社会福祉法人", "協同組合",
]
LEGAL_ABBR = {"(株)": "株式会社", "(有)": "有限会社", "(同)": "合同会社",
              "(資)": "合資会社", "(名)": "合名会社", "(一社)": "一般社団法人",
              "(一財)": "一般財団法人", "(公社)": "公益社団法人", "(公財)": "公益財団法人",
              "(独)": "独立行政法人", "(学)": "学校法人", "(医)": "医療法人", "(福)": "社会福祉法人"}
EN_FORMS_RE = re.compile(
    r",?\s*(co\.?,?\s*ltd\.?|corporation|corp\.?|inc\.?|incorporated|limited|ltd\.?|k\.?k\.?|llc|gmbh|ag|s\.?a\.?|plc|co\.?)\s*$",
    re.I)


LEGAL_OCR_FIXES = [
    (re.compile(r"株[弍武]会社|株式會社|抹式会社|株式会杜"), "株式会社"),
    (re.compile(r"有[限眼]會社"), "有限会社"),
]


def expand_legal_abbr(s: str) -> str:
    t = nfkc(s)
    for k, v in LEGAL_ABBR.items():
        t = t.replace(k, v)
    for pat, rep in LEGAL_OCR_FIXES:
        t = pat.sub(rep, t)
    return t


def company_key(s: str) -> str:
    """表記ゆれを吸収した比較キー（法人格は残す。前株/後株の違いは区別する）。"""
    t = expand_legal_abbr(s)
    t = re.sub(r"[\s・･.,、。'’\"]", "", t)
    return t.lower()


def company_core(s: str) -> str:
    """法人格を除いた中核部分（辞書の候補検索用）。"""
    t = company_key(s)
    for f in LEGAL_FORMS:
        t = t.replace(f, "")
    t = EN_FORMS_RE.sub("", t)
    return t.strip()


# ---------- 都道府県 ----------
PREFECTURES = [
    "北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県", "茨城県", "栃木県",
    "群馬県", "埼玉県", "千葉県", "東京都", "神奈川県", "新潟県", "富山県", "石川県", "福井県",
    "山梨県", "長野県", "岐阜県", "静岡県", "愛知県", "三重県", "滋賀県", "京都府", "大阪府",
    "兵庫県", "奈良県", "和歌山県", "鳥取県", "島根県", "岡山県", "広島県", "山口県", "徳島県",
    "香川県", "愛媛県", "高知県", "福岡県", "佐賀県", "長崎県", "熊本県", "大分県", "宮崎県",
    "鹿児島県", "沖縄県",
]


def fix_address(s: str) -> tuple[str, list[str]]:
    """住所: 英数字の正規化、番地部のハイフン統一、カナ/漢字取り違え補正。"""
    msgs = []
    t = nfkc(s)
    t = re.sub(r"^(?:住所|所在地|address)\s*[:：]?\s*", "", t, flags=re.I)
    # 数字に挟まれたダッシュ類をハイフンに
    t2 = re.sub(rf"(?<=\d)\s*[{DASHES}\-]\s*(?=\d)", "-", t)
    t2 = re.sub(r"(?<=[\u3040-\u30ff\u4e00-\u9fff])\s+(?=\d+(?:-|丁目|番))", "", t2)  # 「丸の内 1-2-3」→「丸の内1-2-3」
    # 数字の後の「一」「ー」も（例: 1ー2ー3）
    if t2 != t:
        msgs.append("番地のハイフンを統一")
    t2 = re.sub(r"(?<=[^\s\d])\s+(?=[都道府県市区町村郡])", "", t2)  # 「神奈川 県」→「神奈川県」
    # 「SF」「1OF」→「5F」「10F」（階数表記の英字化け）
    t2 = re.sub(r"(?<![A-Za-z])([\dOoIlSB]{1,3})(?=F\b|階)",
                lambda m: "".join(DIGIT_CONFUSIONS.get(c, c) for c in m.group(1)), t2)
    t3, m = fix_kana_kanji(t2)
    msgs += m
    t4 = re.sub(r"ヒル(?=\s*\d|\s*$|\s)", "ビル", t3)   # 濁点の読み落とし（「ヒルズ」は対象外）
    if t4 != t3:
        msgs.append("ヒル→ビル（濁点の読み落とし）")
    return squash_spaces(t4), msgs


# ---------- 業務用語による補正（部署・役職） ----------
# 3文字以上の語で、1文字だけ違う箇所を直す（例: 品買保証→品質保証）。
# data/dict/terms.txt（1行1語）に社内でよく出る語を追加できる。
BUILTIN_TERMS = """品質保証 品質管理 品質技術 技術開発 研究開発 商品企画 経営企画 事業企画 生産技術 生産管理
製造技術 製造管理 設計開発 電子制御 電装設計 車両制御 車両実験 実験部 評価試験 信頼性 購買部 調達部
営業部 営業本部 海外営業 国内営業 総務部 人事部 経理部 財務部 法務部 知的財産 情報システム
カスタマーサービス マーケティング ソリューション エンジニアリング プロジェクト センター グループ
本部長 事業部長 部長代理 課長代理 主任研究員 技術顧問 代表取締役 取締役 執行役員""".split()


def fix_terms(s: str, terms: list[str]) -> tuple[str, list[str]]:
    out = s
    msgs = []
    for t in sorted(set(terms), key=len, reverse=True):
        if len(t) < 3 or t in out:
            continue
        n = len(t)
        for i in range(0, len(out) - n + 1):
            seg = out[i:i + n]
            diff = [j for j in range(n) if seg[j] != t[j]]
            # 3文字語は真ん中の1文字違いのみ（「本部電」→「本部長」のような誤補正を防ぐ）
            if len(diff) == 1 and all(is_cjk(c) for c in seg) and (n >= 4 or diff[0] == 1):
                out = out[:i] + t + out[i + n:]
                msgs.append(f"{seg}→{t}")
                break
    return out, (["業務用語で補正: " + ", ".join(msgs)] if msgs else [])


# ---------- メール・URL行の前処理（Windows OCR 特有の化け） ----------
LATIN_CONFUSIONS = {"「": "r", "｢": "r", "｜": "l", "|": "l", "＠": "@", "．": ".", "，": ",", "：": ":"}


def latinize_line(s: str) -> str:
    """メール・URLを含む行を、英数字として読み直しやすい形にする。
    例: 「ta 「0.yamada@example.co. JP」→「tar0.yamada@example.co.JP」
        「example.0 「 g」→「example.0rg」（→ TLD補正で .org）"""
    t = "".join(LATIN_CONFUSIONS.get(c, c) for c in nfkc(s))
    t = re.sub(r"(?<=[A-Za-z0-9])\s*[ー\-‐−]\s*(?=[A-Za-z0-9])", "-", t)
    t = re.sub(r"(?<=[A-Za-z0-9])\s*([.@])\s*(?=[A-Za-z0-9])", r"\1", t)
    # 1〜2文字だけ離れた断片をくっつける（「0 r g」→「0rg」）
    for _ in range(3):
        t = re.sub(r"(?<=[A-Za-z0-9.])\s+(?=[A-Za-z0-9]{1,2}(?:\s|$))", "", t)
    # 「E-mail: ta r0.yamada@」のようにユーザー名が空白で割れた場合
    t = re.sub(r"((?:e-?mai[l1I]|mail)\s*[:.]?\s*)([A-Za-z0-9._%+\-]+(?:\s+[A-Za-z0-9._%+\-]+){1,2})(?=@)",
               lambda m: m.group(1) + m.group(2).replace(" ", ""), t, flags=re.I)
    return t


def fix_en_name(s: str) -> str:
    """英字氏名の先頭 l→I（「lto」→「Ito」、「lchiro」→「Ichiro」）。"""
    return " ".join(("I" + w[1:]) if re.fullmatch(r"l[a-z]{1,}", w) and not re.fullmatch(r"l[aeiouy][a-z]*", w)
                    else w for w in s.split())


# ---------- 似た字の置換で一致するか ----------
CONFUSABLE = {("0", "o"), ("1", "l"), ("1", "i"), ("l", "i"), ("5", "s"), ("8", "b"), ("6", "b"),
              ("2", "z"), ("9", "g"), ("q", "g"), ("u", "v"), ("c", "e"), ("n", "h")}


def confusable_equal(a: str, b: str) -> bool:
    """同じ長さで、違う文字がすべて「OCRで取り違えやすい組」なら True。"""
    if len(a) != len(b) or a == b:
        return a == b
    return all(x == y or (x, y) in CONFUSABLE or (y, x) in CONFUSABLE for x, y in zip(a.lower(), b.lower()))


# ---------- 濁点・半濁点の読み落とし（カタカナ・ひらがな・ゞ/づ/ず） ----------
_DAKU: dict[str, list[str]] = {}
for base, d1, d2 in zip("カキクケコサシスセソタチツテトハヒフヘホウ",
                        "ガギグゲゴザジズゼゾダヂヅデドバビブベボヴ",
                        "　　　　　　　　　　　　　　　パピプペポ　"):
    alts = [x for x in (base, d1, d2) if x != "　"]
    for x in alts:
        _DAKU[x] = alts
for base, d1, d2 in zip("かきくけこさしすせそたちつてとはひふへほ",
                        "がぎぐげござじずぜぞだぢづでどばびぶべぼ",
                        "　　　　　　　　　　　　　　　ぱぴぷぺぽ"):
    alts = [x for x in (base, d1, d2) if x != "　"]
    for x in alts:
        _DAKU[x] = alts
for x in ("ゞ", "づ", "ず"):
    _DAKU[x] = list(dict.fromkeys(_DAKU.get(x, []) + ["ゞ", "づ", "ず"]))


# ---------- 市外局番 → 都道府県（固定電話の地域クロスバリデーション用） ----------
# 県境をまたぐ局番は該当県をすべて列挙し、誤警告を防ぐ。IP電話(050)/携帯(070-090)/着信課金(0120等)は対象外。
AREA_CODE_PREFS: list[tuple[str, set[str]]] = [
    ("011", {"北海道"}), ("0123", {"北海道"}), ("0124", {"北海道"}), ("0125", {"北海道"}),
    ("0126", {"北海道"}), ("013", {"北海道"}), ("014", {"北海道"}), ("015", {"北海道"}), ("016", {"北海道"}),
    ("017", {"青森県"}), ("018", {"秋田県"}), ("019", {"岩手県"}),
    ("022", {"宮城県"}), ("023", {"山形県"}), ("024", {"福島県"}),
    ("025", {"新潟県", "長野県"}), ("026", {"長野県"}), ("027", {"群馬県", "埼玉県"}),
    ("028", {"栃木県", "茨城県", "群馬県"}), ("029", {"茨城県", "栃木県"}),
    ("03", {"東京都", "埼玉県"}),
    ("042", {"東京都", "神奈川県", "埼玉県"}), ("043", {"千葉県"}),
    ("044", {"神奈川県", "東京都"}), ("045", {"神奈川県"}), ("046", {"神奈川県"}),
    ("047", {"千葉県"}), ("048", {"埼玉県", "茨城県"}), ("049", {"埼玉県"}),
    ("052", {"愛知県"}), ("053", {"静岡県", "愛知県"}), ("054", {"静岡県"}),
    ("055", {"山梨県", "静岡県"}), ("056", {"愛知県"}), ("058", {"岐阜県", "愛知県"}), ("059", {"三重県"}),
    ("06", {"大阪府", "兵庫県"}),
    ("072", {"大阪府", "兵庫県", "京都府"}), ("073", {"和歌山県"}), ("074", {"奈良県", "滋賀県", "京都府"}),
    ("075", {"京都府", "大阪府"}), ("076", {"富山県", "石川県"}), ("077", {"滋賀県", "京都府", "福井県"}),
    ("078", {"兵庫県"}), ("079", {"兵庫県"}),
    ("082", {"広島県", "山口県"}), ("083", {"山口県"}), ("084", {"広島県"}),
    ("085", {"鳥取県", "島根県"}), ("086", {"岡山県", "広島県"}),
    ("087", {"香川県"}), ("088", {"徳島県", "高知県"}), ("089", {"愛媛県"}),
    ("092", {"福岡県"}), ("093", {"福岡県"}), ("094", {"福岡県", "佐賀県"}),
    ("095", {"長崎県", "佐賀県"}), ("096", {"熊本県"}), ("097", {"大分県"}),
    ("098", {"沖縄県", "宮崎県"}), ("099", {"鹿児島県"}),
]
AREA_CODE_PREFS.sort(key=lambda kv: -len(kv[0]))


def area_code_prefectures(phone: str) -> set[str] | None:
    """日本の固定電話番号の市外局番から対応する都道府県集合を返す。携帯/050/フリーダイヤル/国際電話は None。"""
    d = re.sub(r"\D", "", phone or "")
    if d.startswith("81") and len(d) >= 11:
        d = "0" + d[2:].lstrip("0")
    if len(d) != 10 or not d.startswith("0"):
        return None
    if d.startswith(("050", "070", "080", "090", "0120", "0800", "0570", "0990")):
        return None
    for prefix, prefs in AREA_CODE_PREFS:
        if d.startswith(prefix):
            return prefs
    return None


def kana_variants(s: str, max_changes: int = 2):
    """濁点・半濁点を付け外しした候補（最大 max_changes 文字）。"""
    pos = [i for i, c in enumerate(s) if c in _DAKU]
    out = []

    def rec(i, cur, changes):
        if i == len(pos):
            if changes:
                out.append("".join(cur))
            return
        rec(i + 1, cur, changes)
        if changes < max_changes:
            p = pos[i]
            for alt in _DAKU[s[p]]:
                if alt != s[p]:
                    cur2 = list(cur)
                    cur2[p] = alt
                    rec(i + 1, cur2, changes + 1)
    rec(0, list(s), 0)
    return out


# ---------- ローマ字 → カタカナ（氏名のフリガナ推定用） ----------
_R2K = {
    "kya": "キャ", "kyu": "キュ", "kyo": "キョ", "sha": "シャ", "shu": "シュ", "sho": "ショ", "she": "シェ",
    "cha": "チャ", "chu": "チュ", "cho": "チョ", "che": "チェ", "nya": "ニャ", "nyu": "ニュ", "nyo": "ニョ",
    "hya": "ヒャ", "hyu": "ヒュ", "hyo": "ヒョ", "mya": "ミャ", "myu": "ミュ", "myo": "ミョ",
    "rya": "リャ", "ryu": "リュ", "ryo": "リョ", "gya": "ギャ", "gyu": "ギュ", "gyo": "ギョ",
    "bya": "ビャ", "byu": "ビュ", "byo": "ビョ", "pya": "ピャ", "pyu": "ピュ", "pyo": "ピョ",
    "ja": "ジャ", "ju": "ジュ", "jo": "ジョ", "je": "ジェ", "jya": "ジャ", "jyu": "ジュ", "jyo": "ジョ",
    "sya": "シャ", "syu": "シュ", "syo": "ショ", "tya": "チャ", "tyu": "チュ", "tyo": "チョ",
    "zya": "ジャ", "zyu": "ジュ", "zyo": "ジョ",
    "shi": "シ", "chi": "チ", "tsu": "ツ", "fu": "フ", "ji": "ジ", "si": "シ", "ti": "チ", "tu": "ツ",
    "hu": "フ", "zi": "ジ", "di": "ヂ", "du": "ヅ", "wo": "ヲ",
    "ka": "カ", "ki": "キ", "ku": "ク", "ke": "ケ", "ko": "コ", "sa": "サ", "su": "ス", "se": "セ", "so": "ソ",
    "ta": "タ", "te": "テ", "to": "ト", "na": "ナ", "ni": "ニ", "nu": "ヌ", "ne": "ネ", "no": "ノ",
    "ha": "ハ", "hi": "ヒ", "he": "ヘ", "ho": "ホ", "ma": "マ", "mi": "ミ", "mu": "ム", "me": "メ", "mo": "モ",
    "ya": "ヤ", "yu": "ユ", "yo": "ヨ", "ra": "ラ", "ri": "リ", "ru": "ル", "re": "レ", "ro": "ロ",
    "wa": "ワ", "ga": "ガ", "gi": "ギ", "gu": "グ", "ge": "ゲ", "go": "ゴ", "za": "ザ", "zu": "ズ", "ze": "ゼ",
    "zo": "ゾ", "da": "ダ", "de": "デ", "do": "ド", "ba": "バ", "bi": "ビ", "bu": "ブ", "be": "ベ", "bo": "ボ",
    "pa": "パ", "pi": "ピ", "pu": "プ", "pe": "ペ", "po": "ポ", "va": "ヴァ", "vi": "ヴィ", "vu": "ヴ",
    "a": "ア", "i": "イ", "u": "ウ", "e": "エ", "o": "オ",
}


def romaji_to_katakana(s: str) -> str:
    """ヘボン式（訓令式の一部も）ローマ字をカタカナにする。読めない文字があれば空文字。
    「oh」「ou」はオウ（Satoh→サトウ）。伸ばす音が「o」だけで書かれた場合（Ito）は区別できない。"""
    t = re.sub(r"[^a-z]", "", (s or "").lower())
    t = re.sub(r"oh(?![aiueo])", "ou", t)
    out, i = "", 0
    while i < len(t):
        c = t[i]
        if c == "n" and (i + 1 == len(t) or t[i + 1] not in "aiueoy"):
            out += "ン"
            i += 1 + (i + 1 < len(t) and t[i + 1] == "n" and (i + 2 == len(t) or t[i + 2] not in "aiueoy"))
            continue
        if c == "m" and i + 1 < len(t) and t[i + 1] in "bmp":   # Namba → ナンバ
            out += "ン"
            i += 1
            continue
        if i + 1 < len(t) and c == t[i + 1] and c not in "aiueon":   # 促音 tt, kk, ss
            out += "ッ"
            i += 1
            continue
        if c == "t" and t[i:i + 3] == "tch":                        # Matcha → マッチャ
            out += "ッ"
            i += 1
            continue
        for L in (3, 2, 1):
            if t[i:i + L] in _R2K:
                out += _R2K[t[i:i + L]]
                i += L
                break
        else:
            return ""
    return out
