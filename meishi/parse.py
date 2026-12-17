"""OCRの行データから名刺の項目（会社名・氏名・電話…）を振り分ける。

手順:
  1) 各行から 書式で判別できる項目（メール・URL・電話/FAX/携帯・郵便番号）を正規表現で抜き出す
  2) 残りの文字列を キーワード（法人格・部署語・役職語）と文字種で分類
  3) 氏名は「漢字/かなだけの短い行のうち、文字が一番大きい行」を採用
ここでは補正（辞書照合など）は行わない。補正は validate.py の役目。
"""
from __future__ import annotations

import re
from typing import Optional

from .models import OcrLine, FieldValue, FIELD_KEYS, STATUS_OK, STATUS_WARNING
from .textnorm import (nfkc, fix_digits, squash_spaces, is_cjk, is_kana, is_kanji,
                       LEGAL_FORMS, PREFECTURES, latinize_line, fix_en_name, fix_kana_kanji, is_katakana)

DEFAULT_CONF = 0.85  # 信頼度を返さないエンジン（Windows OCR）の既定値

# ---------- パターン ----------
PHONE_LABEL = (r"TEL|Tel|tel|PHONE|Phone|phone|電話|代表|直通|ダイヤルイン|DI|D\.I\.|"
               r"FAX|Fax|fax|ファックス|ファクス|携帯電話|携帯|Mobile|MOBILE|mobile|Mob|Cell|CELL|"
               r"T|F|M|P")
PHONE_RE = re.compile(
    rf"(?:(?P<label>{PHONE_LABEL})\s*[.:：/]?\s*)?"
    r"(?P<num>(?:\+\s?81[\s\-]*\(?0?\)?[\s\-]*)?\(?0\d{1,4}\)?[\s\-]*\d{1,4}[\s\-]*\d{3,4})(?!\d)")
ZIP_RE = re.compile(r"(?:〒|亍|T\s?(?=\d{3}[\s\-]?\d{4})|郵便番号)?\s*(?<!\d)(\d{3})\s*-?\s*(\d{4})(?![\d-])")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+\s*[@＠]\s*[A-Za-z0-9\-]+(?:\s*[.,]\s*[A-Za-z0-9\-]+)+")
EMAIL_LABEL_RE = re.compile(r"(?:E-?mai[lI1]|e-?mai[lI1]|EMAIL|Mai[lI1]|mai[lI1]|メール)\s*[:：.]?\s*(\S+)")
URL_RE = re.compile(
    r"(?:https?://|www\.)[A-Za-z0-9\-._~%/?=&#:]+|"
    r"(?<![@\w.])[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.(?:co\.jp|ne\.jp|or\.jp|ac\.jp|go\.jp|com|jp|net|org|biz|info)(?:/[^\s]*)?",
    re.I)

LEGAL_RE = re.compile("|".join(map(re.escape, LEGAL_FORMS)) +
                      r"|株[式弍武]会[社杜]|株式會社|抹式会社"
                      r"|\((?:株|有|同)\)|㈱|㈲|"
                      r"\b(?:Co\.?,?\s*Ltd|Corporation|Corp\.|Inc\.|Ltd\.|Limited|K\.K\.|LLC|GmbH)\b",
                      re.I)
DEPT_RE = re.compile(r"(本部|事業部|部門|部|課|室|係|グループ|チーム|センター|支店|支社|営業所|"
                     r"事業所|工場|研究所|開発所|製作所|局|ユニット|Division|Department|Dept\.?|"
                     r"Section|Group|Center|Centre|Office|Unit)")
TITLES = sorted("""代表取締役社長 代表取締役会長 代表取締役副社長 代表取締役 取締役社長 取締役副社長
専務取締役 常務取締役 取締役 執行役員 上席執行役員 常務執行役員 専務執行役員 社長 副社長 会長
専務 常務 監査役 本部長 副本部長 事業部長 部長 副部長 部長代理 次長 課長 副課長 課長代理 課長補佐
係長 主任 主査 主幹 主事 技師長 技師 室長 所長 副所長 工場長 支店長 支社長 営業所長 センター長
グループ長 グループリーダー チームリーダー リーダー シニアマネージャー マネージャー マネジャー
ゼネラルマネージャー アシスタントマネージャー シニアエンジニア エンジニア スペシャリスト
エキスパート フェロー 顧問 相談役 理事長 理事 教授 准教授 講師 助教 主任研究員 上席研究員 研究員
担当部長 担当課長 担当 チーフ 参事 副参事 参与 代表社員 業務執行社員 代表 CEO COO CTO CFO CIO""".split()
                + ["President", "Vice President", "Director", "General Manager", "Senior Manager",
                   "Manager", "Engineer", "Senior Engineer", "Specialist", "Chief", "Leader",
                   "Professor", "Researcher"], key=len, reverse=True)
TITLE_RE = re.compile("(" + "|".join(map(re.escape, TITLES)) + ")")
BUILDING_RE = re.compile(r"(ビル|タワー|プラザ|ヒルズ|館|棟|\d+F|\d+階|号室|センター|スクエア|Bldg|BLDG|Building)")
CITY_RE = re.compile(r"^[^\s\d]{1,6}?[市区町村郡]")


def _conf(line: OcrLine) -> float:
    return line.confidence if line.confidence is not None else DEFAULT_CONF


def _fv(value: str, line: OcrLine, conf_mul: float = 1.0, msg: str = "") -> FieldValue:
    fv = FieldValue(value=value, raw=value, confidence=round(_conf(line) * conf_mul, 3),
                    status=STATUS_OK if conf_mul >= 1 else STATUS_WARNING, bbox=line.bbox)
    if msg:
        fv.messages.append(msg)
    return fv


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def _phone_kind(label: Optional[str], num: str) -> str:
    lab = (label or "").lower()
    if lab in ("fax", "ファックス", "ファクス", "f"):
        return "fax"
    if lab in ("携帯電話", "携帯", "mobile", "mob", "cell", "m"):
        return "mobile"
    if lab:
        return "tel"
    d = _digits(num)
    if d.startswith("81"):
        d = "0" + d[2:].lstrip("0")
    return "mobile" if re.match(r"0[789]0", d) else "tel"


def is_noise(text: str, conf: Optional[float]) -> bool:
    """枠線・影・ロゴなどから出る意味のない文字列か。"""
    s = (text or "").strip()
    if not s:
        return True
    # 漢字の「一」は名前に含まれるため、連続（罫線化け）や低信頼時のみノイズ扱いする
    if re.fullmatch(r"一{3,}", s):
        return True
    if s == "一" and conf is not None and conf < 0.70:
        return True
    t = re.sub(r"[\s|_=\-ー~.,:;'`\"!]", "", s)
    if len(t) < 2 and not re.search(r"[\u4e00-\u9fff]", t):
        return True
    if conf is not None and conf < 0.35:
        good = sum(1 for c in t if is_cjk(c) or c.isalnum())
        if good < len(s) * 0.6:
            return True
    if re.search(r"(.)\1{5,}", s):  # 同じ文字の連続（罫線の誤認識）
        return True
    return False


DEPT_END_RE = re.compile(r"(?:本部|事業部|部門|部|課|室|係|グループ|チーム|センター|支店|支社|営業所|"
                         r"事業所|工場|研究所|局|ユニット)付?$")


def _only_kana(s: str) -> bool:
    t = s.replace(" ", "").replace("・", "")
    return len(t) >= 2 and all(is_kana(c) for c in t)


def _name_like(s: str) -> bool:
    t = s.replace(" ", "")
    return 2 <= len(t) <= 8 and all(is_kanji(c) or is_kana(c) for c in t) \
        and any(is_kanji(c) for c in t) and s.count(" ") <= 1


EN_NAME_RE = re.compile(r"^[A-Z][a-zA-Z'\-]+(?:\s+[A-Z]\.?)?(?:\s+[A-Z][a-zA-Z'\-]+){1,2}$")


def _is_cjk_fragment(text: str) -> bool:
    t = squash_spaces(nfkc(text)).replace(" ", "")
    if not (1 <= len(t) <= 6):
        return False
    if re.search(r"[@＠\d]|www\.|https?:", t, re.I):
        return False
    return all(is_kanji(c) or is_kana(c) for c in t) and any(is_kanji(c) or is_kana(c) for c in t)


def _merge_same_row_lines(lines: list[OcrLine]) -> list[OcrLine]:
    """同一行上で広い字間により別ボックスに分裂した氏名等（例:「山田」「太郎」、「佐藤」「花子」）を結合する。
    文字サイズや文字種が異なる別列（例: 漢字氏名と小さい英字氏名、メールとURL）は結合しない。"""
    if len(lines) < 2:
        return lines
    # 左から右（x昇順）に並べておくことで、数pxの縦ずれがあっても必ず左端の姓から右側の名を吸収する
    ordered = sorted(lines, key=lambda l: (l.bbox[0], l.bbox[1]))
    merged: list[OcrLine] = []
    used = [False] * len(ordered)
    for i, base in enumerate(ordered):
        if used[i]:
            continue
        used[i] = True
        cur = base
        if not _is_cjk_fragment(cur.text):
            merged.append(cur)
            continue
        # 左から右へ連続する同一行の断片を吸収する
        changed = True
        while changed:
            changed = False
            ax, ay, aw, ah = cur.bbox
            if aw <= 0 or ah <= 0:
                break
            acy = ay + ah / 2.0
            best_j = -1
            best_gap = 1e9
            for j, cand in enumerate(ordered):
                if used[j]:
                    continue
                ct = squash_spaces(nfkc(cand.text))
                if not _is_cjk_fragment(ct):
                    continue
                bx, by, bw, bh = cand.bbox
                if bw <= 0 or bh <= 0:
                    continue
                bcy = by + bh / 2.0
                gap = bx - (ax + aw)
                # 横棒漢字「一」単独は高さが小さくなるため、縦位置が元行内に収まれば高さを緩和して結合
                is_bar_kanji = ct in ("一", "二")
                if is_bar_kanji:
                    same_row = (ay - ah * 0.15 <= bcy <= ay + ah * 1.15)
                    h_ok = bh <= ah * 1.35
                    gap_ok = -ah * 0.2 <= gap <= ah * 1.2
                else:
                    min_h, max_h = min(ah, bh), max(ah, bh)
                    same_row = abs(acy - bcy) <= min_h * 0.45
                    h_ok = (max_h / max(min_h, 1)) <= 1.35
                    gap_ok = -min_h * 0.3 <= gap <= max_h * 2.2
                if not (same_row and h_ok and gap_ok):
                    continue
                comb_len = len(squash_spaces(nfkc(cur.text)).replace(" ", "")) + len(ct.replace(" ", ""))
                if comb_len > 10:
                    continue
                if gap < best_gap:
                    best_gap = gap
                    best_j = j
            if best_j >= 0:
                cand = ordered[best_j]
                used[best_j] = True
                bx, by, bw, bh = cand.bbox
                ct = squash_spaces(nfkc(cand.text))
                # 1文字同士の近接（「雅」+「一」等）は空白なし、それ以外は姓名区切りの半角空白で連結
                sep = "" if (ct in ("一", "二") and best_gap < ah * 0.7) else " "
                new_text = squash_spaces(cur.text) + sep + ct
                nx = min(ax, bx)
                ny = min(ay, by)
                nw = max(ax + aw, bx + bw) - nx
                nh = max(ay + ah, by + bh) - ny
                c1, c2 = cur.confidence, cand.confidence
                if c1 is not None and c2 is not None:
                    conf = min(c1, c2)
                else:
                    conf = c1 if c1 is not None else c2
                cur = OcrLine(new_text, (int(nx), int(ny), int(nw), int(nh)), conf, cur.engine)
                changed = True
        merged.append(cur)
    return merged


def parse_lines(lines: list[OcrLine]) -> dict[str, FieldValue]:
    fields = {k: FieldValue() for k in FIELD_KEYS}
    lines = _merge_same_row_lines(lines)
    lines = sorted(lines, key=lambda l: (l.bbox[1], l.bbox[0]))
    rest: list[tuple[OcrLine, str]] = []     # 書式項目を除いた残り
    address_idx: Optional[int] = None
    extra_phones: list[tuple[str, OcrLine]] = []

    for idx, ln in enumerate(lines):
        text = squash_spaces(nfkc(ln.text))
        if not text or is_noise(text, ln.confidence) or text == "一":
            continue
        work = text
        if re.search(r"[@＠]|(?i:www|http|mai[lI1]|\.\s*(?:co|com|jp|net|org)\b)", work):
            work = latinize_line(work)   # メール・URL行の英字化けを先に直す

        # --- メール ---
        m = EMAIL_RE.search(work)
        if m:
            if not fields["email"].value:
                fields["email"] = _fv(m.group(0), ln)
            work = work.replace(m.group(0), " ")
        else:
            m2 = EMAIL_LABEL_RE.search(work)
            if m2 and not fields["email"].value and re.search(r"[A-Za-z]", m2.group(1)):
                fields["email"] = _fv(m2.group(1), ln, 0.6, "＠を読み取れませんでした")
                work = work.replace(m2.group(0), " ")

        # --- URL ---
        m = URL_RE.search(work)
        if m and "@" not in m.group(0):
            if not fields["url"].value:
                fields["url"] = _fv(m.group(0), ln)
            work = work.replace(m.group(0), " ")
        work = re.sub(r"(?:URL|Web|HP|ホームページ)\s*[:：]?\s*$", " ", work, flags=re.I)

        # --- 郵便番号（電話番号より先に。「〒100-0001」が電話に吸われないように） ---
        dwork, _ = fix_digits(work)
        mz = ZIP_RE.search(dwork)
        after_ns = dwork[mz.end():].replace(" ", "") if mz else ""
        if mz and ("〒" in dwork or "亍" in dwork or "郵便" in dwork or
                   re.fullmatch(r"\s*(?:T|〒|亍)?\s*\d{3}\s*-?\s*\d{4}\s*", dwork) or
                   any(after_ns.startswith(p) for p in PREFECTURES) or
                   CITY_RE.match(after_ns or "")):
            if not fields["zip"].value:
                fields["zip"] = _fv(f"{mz.group(1)}-{mz.group(2)}", ln)
            after = dwork[mz.end():].strip()
            after = re.sub(r"^[^\w]+", "", after)
            if after and not fields["address"].value:
                fields["address"] = _fv(after, ln)
                address_idx = idx
                work = ""
            else:
                work = dwork[:mz.start()] + " " + dwork[mz.end():]
            dwork = work

        # --- 電話・FAX・携帯 ---
        found_phone = False
        for mp in PHONE_RE.finditer(dwork):
            num = mp.group("num")
            d = _digits(num)
            if not (9 <= len(d) <= 13):
                continue
            kind = _phone_kind(mp.group("label"), num)
            if not fields[kind].value:
                fields[kind] = _fv(num.strip(), ln)
            else:
                extra_phones.append((num.strip(), ln))
            found_phone = True
        if found_phone:
            work = PHONE_RE.sub(" ", dwork)
            work = re.sub(rf"\b(?:{PHONE_LABEL})\b\s*[.:：/]?", " ", work)
            work = re.sub(r"[/|]", " ", work)

        work = squash_spaces(work.replace("〒", ""))
        if work and len(re.sub(r"[\W_]", "", work)) >= 1:
            rest.append((ln, work))

    # --- 住所（〒の無い名刺 or 〒の次の行にある場合） ---
    if not fields["address"].value:
        for ln, w in rest:
            wn = w.replace(" ", "")
            if any(wn.startswith(p) for p in PREFECTURES) or \
                    (CITY_RE.match(wn) and re.search(r"\d", wn) and not LEGAL_RE.search(wn)):
                fields["address"] = _fv(w, ln)
                break
    # 住所の続き（ビル名など）を連結
    if fields["address"].value:
        addr_line_y = fields["address"].bbox[1] if fields["address"].bbox else 0
        used = None
        for ln, w in rest:
            if w == fields["address"].value:
                used = (ln, w)
                continue
            if 0 < ln.bbox[1] - addr_line_y < (fields["address"].bbox[3] * 2.5 if fields["address"].bbox else 80) \
                    and BUILDING_RE.search(w) and not LEGAL_RE.search(w) and not DEPT_RE.search(w.replace("センター", "")):
                fields["address"].value += " " + w
                fields["address"].raw = fields["address"].value
                rest = [r for r in rest if r[0] is not ln]
                break
        if used:
            rest = [r for r in rest if r is not used]

    # --- 残り行の分類 ---
    name_cands: list[tuple[OcrLine, str]] = []
    en_cands: list[tuple[OcrLine, str]] = []
    company_cands: list[tuple[OcrLine, str]] = []
    dept_parts: list[tuple[OcrLine, str]] = []
    leftovers: list[tuple[OcrLine, str]] = []
    ambiguous: list[tuple[OcrLine, str]] = []
    for ln, w in rest:
        if LEGAL_RE.search(w):
            company_cands.append((ln, w))
            continue
        # 「主任 山田 太郎」「山田太郎 課長」のように役職と氏名が同じ行
        mt = TITLE_RE.search(w)
        if mt and not (_name_like(w) and len(w.replace(" ", "")) > len(mt.group(1)) + 1
                       and not w.startswith(mt.group(1)) and not w.endswith(mt.group(1))):
            before, title, after = w[:mt.start()].strip(), mt.group(1), w[mt.end():].strip()
            if not fields["title"].value:
                fields["title"] = _fv(title, ln)
            for part in (before, after):
                if not part:
                    continue
                if DEPT_RE.search(part) and not _name_like(part):
                    dept_parts.append((ln, part))
                elif _name_like(part) and DEPT_END_RE.search(part):
                    ambiguous.append((ln, part))
                elif _name_like(part):
                    name_cands.append((ln, part))
                elif EN_NAME_RE.match(fix_en_name(part)):
                    en_cands.append((ln, fix_en_name(part)))
                elif _only_kana(part):
                    fields["name_kana"] = fields["name_kana"] if fields["name_kana"].value else _fv(part, ln)
                else:
                    leftovers.append((ln, part))
            continue
        if _only_kana(w) and len(w.replace(" ", "")) <= 16:
            if not fields["name_kana"].value:
                fields["name_kana"] = _fv(w, ln)
            continue
        if _name_like(w) and DEPT_END_RE.search(w.replace(" ", "")):
            ambiguous.append((ln, w))   # 「設計部」か「阿部」か。文字の大きさで後で判定
            continue
        if DEPT_RE.search(w) and not _name_like(w):
            dept_parts.append((ln, w))
            continue
        if _name_like(w):
            name_cands.append((ln, w))
            continue
        wen = fix_en_name(w)
        if EN_NAME_RE.match(wen) and not re.search(r"(?i)group|division|dept|center|office", wen):
            en_cands.append((ln, wen))
            continue
        leftovers.append((ln, w))

    # 部署語で終わる短い漢字行（「設計部」か「阿部」か）: 名刺で一番大きい文字なら氏名、それ以外は部署
    max_name_h = max((c[0].bbox[3] for c in name_cands), default=0)
    max_other_h = max((ln.bbox[3] for ln, w in rest if not LEGAL_RE.search(w)), default=0)
    for c in ambiguous:
        h = c[0].bbox[3]
        if h >= max_other_h * 0.9 and h > max_name_h * 1.3:
            name_cands.append(c)
        else:
            dept_parts.append(c)

    # 会社名: 法人格を含む行のうち日本語のもの優先、無ければ英語
    if company_cands:
        jp = [c for c in company_cands if any(is_cjk(ch) for ch in c[1])]
        pick = (jp or company_cands)[0]
        fields["company"] = _fv(pick[1], pick[0])
        for c in company_cands:
            fields["company"].add_candidate(c[1])
    # 氏名: 文字の高さが最大の候補
    if name_cands:
        name_cands.sort(key=lambda c: -c[0].bbox[3])
        fields["name"] = _fv(name_cands[0][1], name_cands[0][0])
        for c in name_cands[1:]:
            fields["name"].add_candidate(c[1])
            leftovers.append(c)
    if not fields["name"].value:
        # 漢字の氏名を読めなかった場合: 会社名以外で一番大きい文字の行を「推定」として入れる
        pool = [c for c in leftovers if any(is_kanji(ch) for ch in c[1])
                and len(c[1].replace(" ", "")) <= 10 and not DEPT_RE.search(c[1])]
        if pool:
            g = max(pool, key=lambda c: c[0].bbox[3])
            if g[0].bbox[3] >= max_other_h * 0.8:
                fields["name"] = _fv(g[1], g[0], 0.5, "氏名を特定できず推定（要確認）")
                leftovers = [c for c in leftovers if c is not g]
    if en_cands:
        en_cands.sort(key=lambda c: -c[0].bbox[3])
        fields["name_en"] = _fv(en_cands[0][1], en_cands[0][0])
    if dept_parts:
        dept_parts.sort(key=lambda c: (c[0].bbox[1], c[0].bbox[0]))
        ln0 = dept_parts[0][0]
        fields["department"] = _fv(" ".join(p for _, p in dept_parts), ln0)
    # 法人格の無い会社名（ロゴ風の社名など）: 残りのうち文字が大きく上部にある行を推定
    if not fields["company"].value and leftovers:
        guess = sorted(leftovers, key=lambda c: (-c[0].bbox[3], c[0].bbox[1]))[0]
        fields["company"] = _fv(guess[1], guess[0], 0.6, "法人格が無いため推定（要確認）")
        for c in leftovers:
            fields["company"].add_candidate(c[1])
    if not fields["title"].value:
        # 役職が崩れて読まれた場合（例:「エンジニア」→「工ノン一ア」）。似ていれば要確認付きで入れる
        from rapidfuzz import fuzz
        for ln, w in list(leftovers):
            t, _ = fix_kana_kanji(w.replace(" ", ""))
            if not (3 <= len(t) <= 10) or sum(is_katakana(c) for c in t) < len(t) * 0.6:
                continue
            best = max(TITLES, key=lambda x: fuzz.ratio(t, x))
            if fuzz.ratio(t, best) >= 60:
                fields["title"] = _fv(best, ln, 0.5, f"読み取り「{w}」を役職「{best}」と推定（要確認）")
                fields["title"].raw = w
                leftovers.remove((ln, w))
                break
    for num, ln in extra_phones:
        for k in ("tel", "fax", "mobile"):
            fields[k].add_candidate(num) if fields[k].value else None
    return fields
