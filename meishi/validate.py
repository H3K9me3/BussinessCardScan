"""項目ごとの補正・検証。

parse.py が振り分けた値に対して、次の順で正確性を上げる:
  1) 文字種の文脈補正（textnorm.py）            → status=corrected
  2) 書式検証（メール・電話・郵便番号）           → ok / error
  3) 辞書照合（郵便番号辞書・法人番号辞書）       → verified（辞書で直した場合も verified）
  4) 項目間の突き合わせ（メール↔URL↔会社、郵便番号↔住所、氏名↔メール）
  5) 学習データ（確認済みの過去の名刺）との照合  → verified
最終的に信頼度 confidence を status に応じて調整する。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from rapidfuzz import fuzz

from .models import (FieldValue, STATUS_OK, STATUS_VERIFIED, STATUS_CORRECTED,
                     STATUS_WARNING, STATUS_ERROR, STATUS_EMPTY)
from .textnorm import (is_katakana, romaji_to_katakana, confusable_equal, kana_variants, fix_terms, BUILTIN_TERMS, nfkc, fix_digits, fix_email, email_valid, fix_url, url_host,
                       registrable_domain, fix_address, fix_kana_kanji, expand_legal_abbr,
                       company_key, squash_spaces, PREFECTURES, area_code_prefectures)
from .dictionaries import PostalDict, CorpDict

try:
    import phonenumbers
except ImportError:  # 任意依存
    phonenumbers = None

try:
    import pykakasi
    _KKS = pykakasi.kakasi()
except Exception:  # 任意依存
    _KKS = None

_FREE_DOMAINS = {"gmail", "yahoo", "outlook", "hotmail", "icloud", "me", "live",
                 "docomo", "ezweb", "softbank", "nifty", "ocn", "plala", "example"}


@dataclass
class LearnedData:
    """確認済みの名刺から作る学習データ（db.Database.learned() が生成）。"""
    companies: dict[str, tuple[str, str]] = field(default_factory=dict)  # company_key → (正式名, 法人番号)
    domain_company: dict[str, str] = field(default_factory=dict)         # 登録ドメイン → 会社名
    email_person: dict[str, tuple[str, str]] = field(default_factory=dict)  # メール → (氏名, 会社名)


def _set(fv: FieldValue, value: str, status: str, msg: str = "") -> None:
    if value != fv.value and not fv.raw:
        fv.raw = fv.value
    fv.value = value
    # 状態は「悪い方」を優先して残す（verified で warning を上書きしない）
    if fv.status in (STATUS_WARNING, STATUS_ERROR) and status in (STATUS_OK, STATUS_CORRECTED):
        pass
    else:
        fv.status = status
    if msg and msg not in fv.messages:
        fv.messages.append(msg)


def _replace_head(orig: str, n: int, new_head: str) -> str:
    """orig の先頭 n 文字（空白を数えない）を new_head に置き換える。"""
    cnt = 0
    for i, ch in enumerate(orig):
        if cnt == n:
            return new_head + orig[i:]
        if ch != " ":
            cnt += 1
    return new_head


class Validator:
    def __init__(self, cfg, postal: Optional[PostalDict] = None, corp: Optional[CorpDict] = None,
                 learned: Optional[LearnedData] = None):
        self.cfg = cfg
        self.postal = postal
        self.corp = corp
        self.learned = learned or LearnedData()
        self.terms = list(BUILTIN_TERMS)
        try:
            tf = cfg.dict_dir() / "terms.txt"
            if tf.exists():
                self.terms += [w.strip() for w in tf.read_text(encoding="utf-8").splitlines()
                               if w.strip() and not w.startswith("#")]
        except Exception:
            pass

    # ================= 入口 =================
    def run(self, f: dict[str, FieldValue]) -> dict[str, str]:
        """fields をその場で補正する。戻り値は補助項目（法人番号など）。"""
        extras: dict[str, str] = {}
        for k, fv in f.items():
            if fv.value and not fv.raw:
                fv.raw = fv.value
            if not fv.value:
                fv.status = STATUS_EMPTY
        self._text_fields(f)
        self._estimate_kana(f)
        self._cross_names(f)
        self._url(f)
        self._email(f)
        self._phones(f)
        self._zip_address(f)
        self._cross_phone_address(f)
        self._company(f, extras)
        self._name(f)
        self._finalize(f)
        return extras

    # ================= 個別 =================
    def _text_fields(self, f):
        for k in ("department", "title", "name", "name_kana", "company"):
            fv = f[k]
            if not fv.value:
                continue
            v = squash_spaces(nfkc(fv.value))
            if k == "company":
                v = expand_legal_abbr(v)
            v2, msgs = fix_kana_kanji(v)
            if k in ("department", "title"):
                v2, m2 = fix_terms(v2, self.terms)
                msgs += m2
            if v2 != fv.value:
                _set(fv, v2, STATUS_CORRECTED if msgs else fv.status, "; ".join(msgs))
        if f["name_en"].value:
            v = squash_spaces(nfkc(f["name_en"].value))
            f["name_en"].value = " ".join(w if w.isupper() and len(w) > 1 else w.capitalize() for w in v.split())

    def _name_tokens(self, f) -> set[str]:
        """英字氏名・カナ・漢字氏名から得られるローマ字の語（照合用）。"""
        toks = set()
        for w in re.split(r"[\s.]+", f["name_en"].value.lower()):
            if len(w) >= 2:
                toks.add(re.sub(r"[^a-z]", "", w))
        for k in ("name_kana", "name"):
            for part in f[k].value.split():
                r = self._romaji(part)
                if len(r) >= 2:
                    toks.add(r)
        return {t for t in toks if t}

    # ---------- フリガナの推定 ----------
    def _kana_of(self, kanji: str) -> str:
        if _KKS is None:
            return ""
        return "".join(x["kana"] for x in _KKS.convert(kanji))

    def _roma_sources(self, f) -> tuple[list[str], str]:
        """英字氏名、なければメールのユーザー名から、氏名のローマ字の語を取り出す。"""
        en = [w for w in re.split(r"[\s.,]+", f["name_en"].value) if re.fullmatch(r"[A-Za-z'\-]{2,}", w)]
        if en:
            return [self._norm_roma(w) for w in en], "英字表記"
        e = f["email"].value
        if "@" in e:
            toks = [w for w in re.split(r"[._\-]+", e.split("@")[0].lower()) if re.fullmatch(r"[a-z]{2,}", w)]
            if toks:
                return [self._norm_roma(w) for w in toks], "メールアドレス"
        return [], ""

    def _estimate_kana(self, f):
        """氏名(カナ)が空のとき、漢字の読み・英字氏名・メールアドレスから推定して入れる。
        漢字の読み（辞書）とローマ字が一致した部分は信頼できる。食い違う部分はローマ字を優先し、要確認にする。"""
        kana, name = f["name_kana"], f["name"]
        if kana.value or not name.value or _KKS is None:
            return
        toks, src = self._roma_sources(f)
        parts = name.value.split()
        # 姓名の間に空白が無い場合: ローマ字の語と読みが合う区切り位置を探す
        if len(parts) == 1 and len(toks) >= 2 and len(name.value) >= 2:
            flat = name.value
            for i in range(1, len(flat)):
                a, b = self._romaji(flat[:i]), self._romaji(flat[i:])
                if a in toks and b in toks and a != b:
                    parts = [flat[:i], flat[i:]]
                    _set(name, " ".join(parts), name.status if name.status != STATUS_EMPTY else STATUS_OK,
                         f"姓と名の区切りを{src}から推定")
                    break
            else:
                # 姓だけ読みが合う場合（「伊藤健」と ken.ito）: 姓の直後で区切る（要確認）
                for i in range(len(flat) - 1, 0, -1):
                    if self._romaji(flat[:i]) in toks:
                        parts = [flat[:i], flat[i:]]
                        _set(name, " ".join(parts), STATUS_WARNING, f"姓と名の区切りを{src}から推定（要確認）")
                        break
        readings = [self._kana_of(p) for p in parts]
        romas = [self._romaji(p) for p in parts]
        # ローマ字の語を、どの部分（姓/名）に当てるか: 一致数が多い並び順を採用
        assign: list[str | None] = [None] * len(parts)
        if toks:
            best = -1
            orders = [toks, list(reversed(toks))] if len(toks) == len(parts) else [toks]
            for order in orders:
                cand = [None] * len(parts)
                used = set()
                for i, r in enumerate(romas):
                    for j, t in enumerate(order):
                        if j not in used and t == r:
                            cand[i] = t
                            used.add(j)
                            break
                if len(order) == len(parts):
                    rest = [t for j, t in enumerate(order) if j not in used]
                    for i in range(len(parts)):
                        if cand[i] is None and rest:
                            cand[i] = rest.pop(0)
                score = sum(1 for i, r in enumerate(romas) if cand[i] == r)
                if score > best:
                    best, assign = score, cand
        out, agree, from_roma, alt = [], 0, 0, []
        for i, p in enumerate(parts):
            t = assign[i]
            if t and t == romas[i]:
                out.append(readings[i])            # 辞書の読みとローマ字が一致（伸ばす音も辞書で正しく入る）
                agree += 1
            elif t:
                k = romaji_to_katakana(t)
                if not k:
                    out.append(readings[i])
                    continue
                out.append(k)
                alt.append(readings[i])
                from_roma += 1
            else:
                out.append(readings[i])
        value = " ".join(x for x in out if x)
        if not value:
            return
        kana.value, kana.raw = value, ""
        kana.bbox = name.bbox
        if agree == len(parts):
            kana.status, kana.confidence = STATUS_OK, 0.9
            kana.messages.append(f"漢字の読みと{src}から推定")
        elif from_roma:
            kana.status, kana.confidence = STATUS_WARNING, 0.6
            kana.messages.append(f"{src}から推定（伸ばす音・濁点などを確認）")
            alt = " ".join(r for r in readings if r)              # 漢字の読みどおりの候補
            if alt and all(ch == " " or is_katakana(ch) for ch in alt):
                kana.add_candidate(alt)
        else:
            kana.status, kana.confidence = STATUS_WARNING, 0.6
            if not src:
                kana.messages.append("漢字の読みから推定（人名の読みは要確認）")
            elif agree:
                kana.messages.append(f"姓は{src}と一致。名の読みは漢字から推定（要確認）")
            else:
                kana.messages.append(f"漢字の読みから推定（{src}と一致しない・要確認）")

    def _cross_names(self, f):
        """氏名まわりの項目どうしを突き合わせて、濁点落ちや英字の化けを直す。"""
        kana, en = f["name_kana"], f["name_en"]
        self._space_kana(f)
        if not kana.raw and any("推定" in m for m in kana.messages):
            return   # 推定したカナは英字氏名から作った部分を含むので、英字氏名との照合を「裏付け」にしない（循環になる）
        if kana.value and en.value and _KKS is not None:
            parts = [self._norm_roma(w) for w in en.value.lower().split() if w.isalpha()]
            targets = {"".join(parts), "".join(reversed(parts))}
            kr = self._romaji(kana.value)
            if kr not in targets:
                fixed = None
                flat = kana.value.replace(" ", "")
                for cand in kana_variants(flat):
                    if self._romaji(cand) in targets:
                        fixed = cand
                        break
                if fixed:
                    # 元の空白位置を保つ
                    out, j = [], 0
                    for ch in kana.value:
                        out.append(" " if ch == " " else fixed[j])
                        j += ch != " "
                    _set(kana, "".join(out), STATUS_CORRECTED, "英字氏名と照合して濁点を補正")
                elif fuzz.ratio(kr, max(targets, key=lambda t: fuzz.ratio(kr, t))) < 85:
                    _set(kana, kana.value, STATUS_WARNING, "英字氏名と読みが一致しません")
            else:
                _set(kana, kana.value, STATUS_VERIFIED, "英字氏名と読みが一致")
        self._space_kana(f)

    def _space_kana(self, f):
        """カナに姓名の区切りが無ければ、氏名の区切りに合わせて空白を入れる（「スズキイチロウ」→「スズキ イチロウ」）。"""
        kana = f["name_kana"]
        parts = f["name"].value.split()
        if not kana.value or " " in kana.value or len(parts) != 2 or _KKS is None:
            return
        k1 = self._kana_of(parts[0])
        if k1 and kana.value.startswith(k1) and len(kana.value) > len(k1):
            kana.value = kana.value[:len(k1)] + " " + kana.value[len(k1):]
            return
        # 読みが辞書と違う場合はローマ字の長さで区切る（姓のローマ字に一致する長さの先頭部分）
        r1 = self._romaji(parts[0])
        for i in range(1, len(kana.value)):
            if self._romaji(kana.value[:i]) == r1:
                kana.value = kana.value[:i] + " " + kana.value[i:]
                return

    @staticmethod
    def _norm_roma(s: str) -> str:
        s = re.sub(r"[^a-z]", "", s.lower())
        return s.replace("ou", "o").replace("uu", "u").replace("oh", "o")

    def _fix_email_local(self, f, email: str) -> tuple[str, str]:
        """メールのユーザー名を氏名の英字と突き合わせ、取り違えやすい字（0/o, 1/l…）を直す。"""
        local, dom = email.split("@", 1)
        toks = self._name_tokens(f)
        if not toks:
            return email, ""
        segs = re.split(r"([._\-])", local)
        changed = False
        for i, sg in enumerate(segs):
            if len(sg) < 3 or sg in toks:
                continue
            for t in toks:
                if confusable_equal(sg, t):
                    segs[i] = t
                    changed = True
                    break
        if changed:
            return "".join(segs) + "@" + dom, "氏名の英字表記と照合してユーザー名を補正"
        return email, ""

    def _url(self, f):
        fv = f["url"]
        if not fv.value:
            return
        v, msgs = fix_url(fv.value)
        if v != fv.value:
            _set(fv, v, STATUS_CORRECTED, "; ".join(msgs))
        host = url_host(v)
        if not re.fullmatch(r"[a-z0-9\-]+(\.[a-z0-9\-]+)+", host):
            _set(fv, fv.value, STATUS_WARNING, "URLの形式が不正です")

    def _email(self, f):
        fv = f["email"]
        if not fv.value:
            return
        v, msgs = fix_email(fv.value)
        url_dom = registrable_domain(url_host(f["url"].value)) if f["url"].value else ""
        # ＠が読めていない場合、URLのドメインを手がかりに復元
        if "@" not in v and url_dom:
            flat = v.replace(" ", "")
            for sep_len in (1, 0):  # ＠が別の1文字に化けた／欠落した
                head = flat[:-(len(url_dom))] if flat.endswith(url_dom) else ""
                if head:
                    head = head[:-sep_len] if sep_len and len(head) > 1 else head
                    cand = f"{head}@{url_dom}"
                    if email_valid(cand):
                        v = cand
                        msgs.append("＠をURLのドメインから復元")
                        break
        if v != fv.value:
            _set(fv, v, STATUS_CORRECTED if msgs else fv.status, "; ".join(msgs))
        if not email_valid(v):
            if "@" not in v and url_dom and re.fullmatch(r"[a-z0-9._%+\-]+", v):
                fv.add_candidate(f"{v}@{url_dom}")   # ドメイン部分を読めなかった場合の候補
                _set(fv, v, STATUS_ERROR, "ドメインを読み取れませんでした（URLから候補を作成）")
            else:
                _set(fv, v, STATUS_ERROR, "メールアドレスの形式が不正です")
            return
        v2, msg = self._fix_email_local(f, v)
        if v2 != v:
            v = v2
            _set(fv, v, STATUS_CORRECTED, msg)
            if not f["name_kana"].raw and any("推定" in m for m in f["name_kana"].messages):
                f["name_kana"] = FieldValue()
                self._estimate_kana(f)
        dom = registrable_domain(v.split("@")[1])
        if url_dom:
            if dom == url_dom or v.split("@")[1].endswith(url_dom):
                _set(fv, v, STATUS_VERIFIED, "URLとドメインが一致")
                if f["url"].status in (STATUS_OK, STATUS_CORRECTED):
                    _set(f["url"], f["url"].value, STATUS_VERIFIED, "メールとドメインが一致")
            elif fuzz.ratio(dom, url_dom) >= 80:
                # どちらかが誤認識。候補を出して要確認
                fixed = v.split("@")[0] + "@" + url_dom
                fv.add_candidate(fixed)
                f["url"].add_candidate(f["url"].value.replace(registrable_domain(url_host(f["url"].value)), dom))
                _set(fv, v, STATUS_WARNING, f"URLのドメイン({url_dom})と僅かに異なります")
        # 学習データ: 既知のメール
        if v in self.learned.email_person:
            _set(fv, v, STATUS_VERIFIED, "登録済みの名刺と一致")

    def _phones(self, f):
        for k in ("tel", "fax", "mobile"):
            fv = f[k]
            if not fv.value:
                continue
            v, msgs = fix_digits(fv.value)
            v = re.sub(r"[^\d+()\-\s]", "", v).strip()
            if v != fv.value:
                _set(fv, v, STATUS_CORRECTED if msgs else fv.status, "; ".join(msgs))
            formatted, valid, is_mobile = self._format_phone(v)
            if formatted and formatted != fv.value:
                fv.value = formatted
            if not valid:
                _set(fv, fv.value, STATUS_ERROR if len(re.sub(r"\D", "", v)) < 9 else STATUS_WARNING,
                     "電話番号として不正な桁数・局番です")
            elif k == "mobile" and is_mobile is False:
                _set(fv, fv.value, STATUS_WARNING, "携帯番号の形式ではありません")
            for c in list(fv.candidates):
                fc, _, _ = self._format_phone(fix_digits(c)[0])
                if fc and fc != c:
                    fv.candidates[fv.candidates.index(c)] = fc

    @staticmethod
    def _format_phone(v: str) -> tuple[str, bool, Optional[bool]]:
        d = re.sub(r"\D", "", v)
        if phonenumbers is None:
            ok = (len(d) in (10, 11) and d.startswith("0")) or d.startswith("81")
            return v, ok, d.startswith(("070", "080", "090")) if ok else None
        try:
            region = None if v.strip().startswith("+") else "JP"
            pn = phonenumbers.parse(v, region)
            valid = phonenumbers.is_valid_number(pn)
            if not valid:
                return v, False, None
            fmt = (phonenumbers.PhoneNumberFormat.NATIONAL if pn.country_code == 81
                   else phonenumbers.PhoneNumberFormat.INTERNATIONAL)
            t = phonenumbers.number_type(pn)
            mobile = t in (phonenumbers.PhoneNumberType.MOBILE,)
            return phonenumbers.format_number(pn, fmt), True, mobile
        except Exception:
            return v, False, None

    def _zip_address(self, f):
        z, a = f["zip"], f["address"]
        if z.value:
            v, msgs = fix_digits(z.value)
            d = re.sub(r"\D", "", v)
            if len(d) == 7:
                nv = f"{d[:3]}-{d[3:]}"
                if nv != z.value:
                    _set(z, nv, STATUS_CORRECTED if msgs else z.status, "; ".join(msgs))
            else:
                _set(z, z.value, STATUS_ERROR, "郵便番号は7桁です")
        if a.value:
            v, msgs = fix_address(a.value)
            if v != a.value:
                _set(a, v, STATUS_CORRECTED if any("取り違え" in m for m in msgs) else a.status,
                     "; ".join(msgs))
            self._fix_prefecture(a)

        if not (self.postal and self.postal.ok):
            return
        zip7 = re.sub(r"\D", "", z.value)
        entries = self.postal.lookup(zip7) if len(zip7) == 7 else []
        # 郵便番号の1桁誤認識を住所から自動修復（辞書未登録または住所不一致時）
        if z.value and len(zip7) == 7 and a.value and not entries:
            addr_zips = self.postal.zips_for_address(a.value)
            near = [zz for zz, _ in addr_zips if len(zz) == 7 and sum(x != y for x, y in zip(zip7, zz)) == 1]
            if len(near) == 1:
                fixed_zip = f"{near[0][:3]}-{near[0][3:]}"
                _set(z, fixed_zip, STATUS_CORRECTED, f"住所から郵便番号の1桁誤認識を補正（元: {z.value}）")
                zip7 = near[0]
                entries = self.postal.lookup(zip7)
        if z.value and len(zip7) == 7 and not entries:
            _set(z, z.value, STATUS_WARNING, "郵便番号辞書に存在しない番号です")
        if entries and a.value:
            addr = a.value.replace(" ", "")
            best, best_score, best_prefix = None, 0.0, ""
            for e in entries:
                for prefix in (e["pref"] + e["city"] + e["town"], e["city"] + e["town"],
                               e["pref"] + e["city"], e["city"]):
                    if not prefix:
                        continue
                    if addr.startswith(prefix):
                        best, best_score, best_prefix = e, 100.0, prefix
                        break
                    s = fuzz.ratio(addr[:len(prefix)], prefix)
                    if s > best_score:
                        best, best_score, best_prefix = e, s, prefix
                if best_score == 100:
                    break
            if best_score == 100:
                _set(a, _replace_head(a.value, len(best_prefix), best_prefix), STATUS_VERIFIED,
                     "郵便番号と住所が一致")
                _set(z, z.value, STATUS_VERIFIED, "住所と一致")
            elif best_score >= self.cfg.address_auto_fix_score:
                # 元の空白（ビル名の前など）を保つため、先頭の文字数分だけ置き換える
                new = _replace_head(a.value, len(best_prefix), best_prefix)
                _set(a, new, STATUS_VERIFIED, f"郵便番号辞書で補正（一致度{best_score:.0f}）")
                _set(z, z.value, STATUS_VERIFIED, "住所と一致")
            else:
                # 郵便番号側の1桁誤認識でないか住所から逆引きチェック
                addr_zips = self.postal.zips_for_address(a.value)
                near = [zz for zz, _ in addr_zips if len(zz) == 7 and sum(x != y for x, y in zip(zip7, zz)) == 1]
                if len(near) == 1:
                    fixed_zip = f"{near[0][:3]}-{near[0][3:]}"
                    _set(z, fixed_zip, STATUS_CORRECTED, f"住所と照合して郵便番号の1桁誤認識を補正（元: {z.value}）")
                    _set(a, a.value, STATUS_VERIFIED, "補正後の郵便番号と一致")
                else:
                    _set(a, a.value, STATUS_WARNING, "郵便番号と住所が一致しません")
                    _set(z, z.value, STATUS_WARNING, "住所と一致しません")
                    for zz, full in addr_zips:
                        z.add_candidate(f"{zz[:3]}-{zz[3:]}")
            # 事業所個別番号なら会社名とも照合
            for e in entries:
                if e["office"] and f["company"].value:
                    if fuzz.ratio(company_key(e["office"]), company_key(f["company"].value)) >= 85:
                        _set(f["company"], f["company"].value, STATUS_VERIFIED, "事業所郵便番号の名称と一致")
                    else:
                        f["company"].add_candidate(e["office"])
        elif a.value and not z.value:
            for zz, full in self.postal.zips_for_address(a.value):
                z.add_candidate(f"{zz[:3]}-{zz[3:]}")
            if z.candidates:
                z.messages.append("住所から推定した候補があります")

    def _cross_phone_address(self, f):
        """固定電話・FAXの市外局番と住所の都道府県を照合し、地域不一致を警告する。"""
        addr = f["address"].value.replace(" ", "")
        pref = next((p for p in PREFECTURES if addr.startswith(p)), "")
        if not pref:
            return
        for k in ("tel", "fax"):
            fv = f[k]
            if not fv.value or fv.status == STATUS_ERROR:
                continue
            prefs = area_code_prefectures(fv.value)
            if prefs is not None and pref not in prefs:
                _set(fv, fv.value, STATUS_WARNING,
                     f"市外局番が住所（{pref}）と一致しません（誤認識の可能性）")

    @staticmethod
    def _fix_prefecture(a: FieldValue):
        v = a.value
        if any(v.startswith(p) for p in PREFECTURES):
            return
        for p in PREFECTURES:
            head = v[:len(p)]
            if len(head) == len(p) and fuzz.ratio(head, p) >= 66 and head[-1] == p[-1]:
                _set(a, p + v[len(p):], STATUS_CORRECTED, f"都道府県名を補正: {head}→{p}")
                return

    def _domain_brand(self, f) -> str:
        """メールまたはURLのドメインから企業名照合に使えるブランド語（例: acme）を返す。"""
        dom = self._email_domain(f) or (registrable_domain(url_host(f["url"].value)) if f["url"].value else "")
        if not dom or "." not in dom:
            return ""
        sld = dom.split(".")[0].lower()
        return sld if len(sld) >= 3 and sld not in _FREE_DOMAINS else ""

    def _company(self, f, extras):
        fv = f["company"]
        if fv.value and re.match(r"^[ー・ァィゥェォッャュョヮ\-]", fv.value):
            _set(fv, fv.value, STATUS_WARNING, "先頭の文字が欠けている可能性があります（画像で確認）")
        if not fv.value:
            # メールのドメインから既知の会社を補完
            dom = self._email_domain(f)
            if dom and dom in self.learned.domain_company:
                _set(fv, self.learned.domain_company[dom], STATUS_VERIFIED, "メールドメインから補完（登録済みの名刺）")
            return
        key = company_key(fv.value)
        # 1) 学習データ（確認済みの名刺）
        if key in self.learned.companies:
            name, num = self.learned.companies[key]
            _set(fv, name, STATUS_VERIFIED, "登録済みの会社名と一致")
            if num:
                extras["corporate_number"] = num
            return
        for kv in kana_variants(key, max_changes=1):
            if kv in self.learned.companies:
                name, num = self.learned.companies[kv]
                _set(fv, name, STATUS_VERIFIED, "登録済みの会社名で補正（濁点・仮名ゆれ）")
                if num:
                    extras["corporate_number"] = num
                return
        best_learned = None
        for k2, (name, num) in self.learned.companies.items():
            s = fuzz.ratio(key, k2)
            if s >= self.cfg.company_auto_fix_score and (not best_learned or s > best_learned[0]):
                best_learned = (s, name, num)
        dom = self._email_domain(f)
        if dom and dom in self.learned.domain_company:
            known = self.learned.domain_company[dom]
            s = fuzz.ratio(key, company_key(known))
            if s >= self.cfg.company_suggest_score:
                best_learned = max(best_learned or (0, "", ""), (s + 5, known, ""))
            else:
                fv.add_candidate(known)
        if best_learned:
            _set(fv, best_learned[1], STATUS_VERIFIED,
                 f"登録済みの会社名で補正（一致度{min(best_learned[0], 100):.0f}）")
            if best_learned[2]:
                extras["corporate_number"] = best_learned[2]
            return
        # 2) 法人番号辞書
        if not (self.corp and self.corp.ok):
            return
        addr = f["address"].value.replace(" ", "")
        pref = next((p for p in PREFECTURES if addr.startswith(p)), "")
        brand = self._domain_brand(f)
        cands = self.corp.candidates(fv.value, pref=pref, domain=brand)
        key_variants = set(kana_variants(key, max_changes=1))
        scored = []
        for c in cands:
            ck = company_key(c["name"])
            s = fuzz.ratio(key, ck)
            if c["name_en"]:
                s = max(s, fuzz.ratio(key, company_key(c["name_en"])))
            bonus = 0.0
            if ck in key_variants:
                bonus += 4.0
            if addr and c["pref"] and addr.startswith(c["pref"]):
                bonus += 4.0
            if addr and c["city"] and c["city"] in addr:
                bonus += 4.0
            if brand:
                en_flat = re.sub(r"[^a-z]", "", (c.get("name_en") or "").lower())
                fu_roma = self._romaji(c.get("furigana") or "")
                nm_roma = self._romaji(c["name"])
                if brand in en_flat or (fu_roma and brand in fu_roma) or (nm_roma and brand in nm_roma):
                    bonus += 6.0
            scored.append((s, s + bonus if s >= self.cfg.company_suggest_score else s, c))
        scored.sort(key=lambda x: (-x[1], -x[0]))
        if not scored or scored[0][0] < self.cfg.company_suggest_score:
            fv.messages.append("法人番号辞書に該当なし")
            if fv.status == STATUS_OK:
                fv.confidence = min(fv.confidence, 0.79)
            return
        top_raw, top_adj, top = scored[0]
        second_adj = scored[1][1] if len(scored) > 1 else 0
        same_name = [c for r, a, c in scored if company_key(c["name"]) == company_key(top["name"])]
        for r, a, c in scored[:5]:
            fv.add_candidate(c["name"])
        unique = top_adj - second_adj >= 3 or company_key(scored[1][2]["name"]) == company_key(top["name"]) \
            if len(scored) > 1 else True
        if top_adj >= self.cfg.company_auto_fix_score and unique:
            if top_raw == 100:
                msg = "法人番号辞書と一致"
            else:
                why = "（所在地/ドメインも一致）" if top_adj > top_raw else ""
                msg = f"法人番号辞書で補正 一致度{top_raw:.0f}{why}"
            fv.candidates = [x for x in fv.candidates if x != top["name"]]
            if top["name"] != fv.value:
                fv.add_candidate(fv.value)
            _set(fv, top["name"], STATUS_VERIFIED, msg)
            extras["corporate_number"] = top["number"] if len(same_name) == 1 or top_adj > top_raw else ""
            if len(same_name) > 1 and top_adj == top_raw:
                _set(fv, fv.value, STATUS_WARNING, f"同名の法人が{len(same_name)}社あります（法人番号を確認）")
        else:
            _set(fv, fv.value, STATUS_WARNING,
                 f"法人番号辞書に近い候補あり（一致度{top_raw:.0f}）。▼から選択してください")

    @staticmethod
    def _email_domain(f) -> str:
        e = f["email"].value
        return registrable_domain(e.split("@")[1]) if "@" in e else ""

    def _name(self, f):
        fv = f["name"]
        if not fv.value:
            return
        e = f["email"].value
        if e in self.learned.email_person:
            known = self.learned.email_person[e][0]
            if known and known != fv.value:
                fv.add_candidate(known)
                if fuzz.ratio(known.replace(" ", ""), fv.value.replace(" ", "")) >= 75:
                    _set(fv, known, STATUS_VERIFIED, "同じメールの登録済み氏名で補正")
                    return
            elif known:
                _set(fv, fv.value, STATUS_VERIFIED, "登録済みの名刺と一致")
                return
        # 読み（ローマ字）とメールのユーザー名・英字表記を突き合わせ
        if _KKS is None:
            return
        refs = []
        if "@" in e:
            refs.append(re.sub(r"[^a-z]", " ", e.split("@")[0].lower()))
        if f["name_en"].value:
            refs.append(f["name_en"].value.lower())
        if f["name_kana"].value:
            refs.append(self._romaji(f["name_kana"].value))
        if not refs:
            return
        parts = [p for p in re.split(r"\s+", fv.value) if p]
        romas = [self._romaji(p) for p in parts] if len(parts) > 1 else [self._romaji(fv.value)]
        # カナ表記との読み比較（人名の読みは辞書で決まらないので、大きく違うときだけ信頼度を下げる）
        if f["name_kana"].value:
            kr = self._romaji(f["name_kana"].value)
            nr = self._romaji(fv.value.replace(" ", ""))
            if kr and nr and fuzz.ratio(kr, nr) < 50:
                fv.confidence = min(fv.confidence, 0.7)
                fv.messages.append("カナ表記と漢字の読みが大きく異なります（誤認識の可能性）")
        hits = [len(r) >= 2 and any(r in ref.replace(" ", "") for ref in refs) for r in romas]
        if romas and all(hits):
            _set(fv, fv.value, STATUS_VERIFIED, "読みがメール/英字表記と一致")
        elif any(hits):
            fv.messages.append("姓または名の一方だけ読みが一致（もう一方を確認）")

    @classmethod
    def _romaji(cls, s: str) -> str:
        if _KKS is None:
            return ""
        r = "".join(x["hepburn"] for x in _KKS.convert(s))
        return cls._norm_roma(r)

    # ================= 信頼度の確定 =================
    @staticmethod
    def _finalize(f):
        for fv in f.values():
            if not fv.value:
                fv.status = STATUS_EMPTY
                fv.confidence = 0.0
                continue
            c = fv.confidence or 0.85
            if fv.status == STATUS_VERIFIED:
                c = max(c, 0.97)
            elif fv.status == STATUS_CORRECTED:
                c = min(c, 0.75)
            elif fv.status == STATUS_WARNING:
                c = min(c, 0.5)
            elif fv.status == STATUS_ERROR:
                c = min(c, 0.2)
            fv.confidence = round(c, 3)
            fv.candidates = [x for x in dict.fromkeys(fv.candidates) if x and x != fv.value][:8]
