"""オフライン辞書の構築と検索。

1) 郵便番号辞書  data/dict/postal.db
   入力: 日本郵便「住所の郵便番号」 KEN_ALL.CSV（Shift_JIS） または utf_ken_all.csv（UTF-8）
         ＋ 任意で「事業所の個別郵便番号」 JIGYOSYO.CSV（Shift_JIS）
   ※ 大企業の名刺は事業所個別番号（例: 〒100-8xxx）が多い。JIGYOSYOがあると
     郵便番号→会社名の照合まで効く。

2) 法人番号辞書  data/dict/corp.db
   入力: 国税庁 法人番号公表サイト「基本3情報ダウンロード」の CSV（Unicode版）。
         全件ファイル または 都道府県別ファイル（zipのままでも可）。
   会社名の誤認識補正（あいまい一致）と法人番号の付与に使う。
   FTS5 trigram で候補を絞り、rapidfuzz で順位付けする。

どちらも「ダウンロード済みのファイルを取り込む」だけで、アプリは外部通信しない。
"""
from __future__ import annotations

import csv
import io
import re
import sqlite3
import zipfile
from pathlib import Path
from typing import Callable, Iterable, Optional

from .textnorm import nfkc, company_key, company_core, kana_variants, PREFECTURES

Progress = Optional[Callable[[str], None]]


def _open_text(path: Path) -> Iterable[tuple[str, io.TextIOBase]]:
    """CSV/ZIPを開いて (名前, テキストストリーム) を返す。文字コードは自動判定。"""
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if n.lower().endswith(".csv"):
                    raw = z.read(n)
                    yield n, io.StringIO(_decode(raw))
    else:
        yield path.name, io.StringIO(_decode(path.read_bytes()))


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


# ======================= 郵便番号 =======================
def build_postal_db(db_path: Path, files: list[Path], progress: Progress = None) -> int:
    con = sqlite3.connect(db_path)
    con.executescript("""
        DROP TABLE IF EXISTS postal;
        CREATE TABLE postal(zip TEXT, pref TEXT, city TEXT, town TEXT, office TEXT, full TEXT);
    """)
    n = 0
    for f in files:
        for name, fp in _open_text(Path(f)):
            rows = []
            for row in csv.reader(fp):
                if len(row) >= 13 and re.fullmatch(r"\d{7}", row[7] or ""):
                    # JIGYOSYO.CSV: 3=都道府県 4=市区町村 5=町域 6=番地 7=郵便番号 2=事業所名
                    z, pref, city, town = row[7], row[3], row[4], row[5] + row[6]
                    office = nfkc(row[2])
                elif len(row) >= 9 and re.fullmatch(r"\d{7}", row[2] or ""):
                    # KEN_ALL: 2=郵便番号 6=都道府県 7=市区町村 8=町域
                    z, pref, city, town, office = row[2], row[6], row[7], row[8], ""
                    if town in ("以下に掲載がない場合",) or "の次に番地がくる場合" in town:
                        town = ""
                    town = re.sub(r"（.*", "", town)  # 「（次のビルを除く）」等を除去
                else:
                    continue
                pref, city, town = nfkc(pref), nfkc(city), nfkc(town)
                rows.append((z, pref, city, town, office, pref + city + town))
            con.executemany("INSERT INTO postal VALUES (?,?,?,?,?,?)", rows)
            n += len(rows)
            if progress:
                progress(f"{name}: {len(rows):,} 件")
    con.execute("CREATE INDEX idx_postal_zip ON postal(zip)")
    con.execute("CREATE INDEX idx_postal_full ON postal(full)")
    con.commit()
    con.close()
    return n


class PostalDict:
    def __init__(self, db_path: Path):
        self.ok = db_path.exists()
        self.con = sqlite3.connect(db_path, check_same_thread=False) if self.ok else None

    def lookup(self, zip7: str) -> list[dict]:
        if not self.ok or not zip7:
            return []
        cur = self.con.execute("SELECT pref, city, town, office FROM postal WHERE zip=?", (zip7,))
        return [dict(pref=a, city=b, town=c, office=d) for a, b, c, d in cur.fetchall()]

    def zips_for_address(self, address: str, limit: int = 5) -> list[tuple[str, str]]:
        """住所の先頭（都道府県＋市区町村＋町域）から郵便番号候補を探す。
        完全一致で見つからない場合は、同一都道府県内でファジー照合して誤認識住所からも候補を返す。"""
        if not self.ok or not address:
            return []
        a = re.sub(r"\s", "", nfkc(address))
        # 都道府県が省略されている名刺に対応するため、市区町村からでも探す
        cur = self.con.execute(
            "SELECT DISTINCT zip, full FROM postal WHERE office='' AND town<>'' AND "
            "(? LIKE full || '%' OR ? LIKE city || town || '%') ORDER BY length(full) DESC LIMIT ?",
            (a, a, limit))
        rows = cur.fetchall()
        if rows:
            return rows
        # ファジーフォールバック（町域・市区町村に1〜2文字のOCR誤認識がある場合）
        from rapidfuzz import fuzz
        pref = next((p for p in PREFECTURES if a.startswith(p)), "")
        if pref:
            pool = self.con.execute(
                "SELECT DISTINCT zip, full, city, town FROM postal WHERE office='' AND town<>'' AND pref=?",
                (pref,)).fetchall()
        else:
            pool = self.con.execute(
                "SELECT DISTINCT zip, full, city, town FROM postal WHERE office='' AND town<>'' LIMIT 5000"
            ).fetchall()
        scored = []
        for z, full, city, town in pool:
            target = full if pref else (city + town)
            if not target:
                continue
            head = a[:len(target) + 1]
            s = fuzz.ratio(head[:len(target)], target)
            if s >= 72.0:
                scored.append((s, len(target), z, full))
        scored.sort(key=lambda x: (-x[0], -x[1]))
        return [(z, full) for _, _, z, full in scored[:limit]]


# ======================= 法人番号 =======================
# 国税庁 法人番号 基本3情報CSV（Unicode, ヘッダーなし）の列（0始まり）
CORP_COL_NUMBER = 1
CORP_COL_NAME = 6
CORP_COL_PREF = 9
CORP_COL_CITY = 10
CORP_COL_CLOSE_DATE = 18
CORP_COL_LATEST = 23
CORP_COL_EN_NAME = 24
CORP_COL_FURIGANA = 28


def build_corp_db(db_path: Path, files: list[Path], progress: Progress = None,
                  active_only: bool = True) -> int:
    con = sqlite3.connect(db_path)
    con.executescript("""
        DROP TABLE IF EXISTS corp;
        DROP TABLE IF EXISTS corp_fts;
        CREATE TABLE corp(id INTEGER PRIMARY KEY, number TEXT, name TEXT, name_key TEXT,
                          core TEXT, pref TEXT, city TEXT, name_en TEXT, furigana TEXT);
    """)
    fts_ok = True
    try:
        con.execute("CREATE VIRTUAL TABLE corp_fts USING fts5(core, name_en, content='corp', "
                    "content_rowid='id', tokenize='trigram')")
    except sqlite3.OperationalError:
        fts_ok = False  # 古いSQLite。LIKE検索にフォールバック
    n = 0
    for f in files:
        for name, fp in _open_text(Path(f)):
            batch = []
            for row in csv.reader(fp):
                if len(row) <= CORP_COL_NAME or not re.fullmatch(r"\d{13}", row[CORP_COL_NUMBER] or ""):
                    continue
                if len(row) > CORP_COL_LATEST and row[CORP_COL_LATEST] == "0":
                    continue  # 最新履歴でない行
                if active_only and len(row) > CORP_COL_CLOSE_DATE and row[CORP_COL_CLOSE_DATE]:
                    continue  # 閉鎖済み
                nm = nfkc(row[CORP_COL_NAME])
                en = row[CORP_COL_EN_NAME] if len(row) > CORP_COL_EN_NAME else ""
                fu = row[CORP_COL_FURIGANA] if len(row) > CORP_COL_FURIGANA else ""
                batch.append((row[CORP_COL_NUMBER], nm, company_key(nm), company_core(nm),
                              row[CORP_COL_PREF] if len(row) > CORP_COL_PREF else "",
                              row[CORP_COL_CITY] if len(row) > CORP_COL_CITY else "",
                              nfkc(en), fu))
                if len(batch) >= 50000:
                    _insert_corp(con, batch)
                    n += len(batch)
                    batch = []
                    if progress:
                        progress(f"{name}: {n:,} 件 取込中…")
            _insert_corp(con, batch)
            n += len(batch)
            if progress:
                progress(f"{name}: 累計 {n:,} 件")
    if progress:
        progress("索引を作成中…（数分かかることがあります）")
    con.execute("CREATE INDEX idx_corp_key ON corp(name_key)")
    con.execute("CREATE INDEX idx_corp_core ON corp(core)")
    if fts_ok:
        con.execute("INSERT INTO corp_fts(corp_fts) VALUES('rebuild')")
    con.commit()
    con.execute("VACUUM")
    con.close()
    return n


def _insert_corp(con, batch):
    con.executemany("INSERT INTO corp(number,name,name_key,core,pref,city,name_en,furigana) "
                    "VALUES (?,?,?,?,?,?,?,?)", batch)


class CorpDict:
    def __init__(self, db_path: Path):
        self.ok = db_path.exists()
        self.con = sqlite3.connect(db_path, check_same_thread=False) if self.ok else None
        self.fts = False
        if self.ok:
            try:
                self.con.execute("SELECT 1 FROM corp_fts LIMIT 1")
                self.fts = True
            except sqlite3.OperationalError:
                pass

    def count(self) -> int:
        return self.con.execute("SELECT count(*) FROM corp").fetchone()[0] if self.ok else 0

    def exact_number(self, name: str) -> str:
        """表記ゆれを吸収して完全一致する法人の法人番号（1社に決まる場合のみ）。"""
        if not self.ok or not name:
            return ""
        rows = self.con.execute("SELECT number FROM corp WHERE name_key=? LIMIT 2",
                                (company_key(name),)).fetchall()
        return rows[0][0] if len(rows) == 1 else ""

    def candidates(self, name: str, limit: int = 300, pref: str = "", domain: str = "") -> list[dict]:
        """OCR結果の会社名に近い法人を候補として返す（順位付けは呼び出し側）。
        濁点・ゞ/づ/ずゆれ展開・FTS5 trigram・メールドメイン手がかりを併用する。"""
        if not self.ok or (not name and not domain):
            return []
        key = company_key(name) if name else ""
        core = company_core(name) if name else ""
        cols = "number,name,pref,city,name_en,furigana"
        rows: list[tuple] = []
        if key:
            keys = [key] + kana_variants(key, max_changes=1)[:10]
            ph = ",".join("?" for _ in keys)
            rows += self.con.execute(f"SELECT {cols} FROM corp WHERE name_key IN ({ph}) LIMIT 30", keys).fetchall()
        if len(core) >= 3 and self.fts:
            cores = [core] + kana_variants(core, max_changes=1)[:6]
            grams: list[str] = []
            for cr in cores:
                for i in range(len(cr) - 2):
                    g = cr[i:i + 3]
                    if g not in grams:
                        grams.append(g)
            grams = grams[:24]
            q = " OR ".join('"' + g.replace('"', '""') + '"' for g in grams)
            try:
                rows += self.con.execute(
                    "SELECT c.number,c.name,c.pref,c.city,c.name_en,c.furigana FROM corp_fts f "
                    "JOIN corp c ON c.id=f.rowid WHERE corp_fts MATCH ? ORDER BY rank LIMIT ?",
                    (q, limit)).fetchall()
            except sqlite3.OperationalError:
                pass
        elif core:
            pats = list(dict.fromkeys([core[:2] + "%"] + [v[:2] + "%" for v in kana_variants(core, 1)[:4]]))
            for pat in pats:
                rows += self.con.execute(
                    f"SELECT {cols} FROM corp WHERE core=? OR core LIKE ? LIMIT ?",
                    (core, pat, limit)).fetchall()
        # FTSで候補が少ない場合は 2-gram 部分一致（都道府県絞り込み優先）で補完
        if len(rows) < 5 and len(core) >= 2:
            bigrams = list(dict.fromkeys(core[i:i + 2] for i in range(len(core) - 1)))[:4]
            for bg in bigrams:
                if pref:
                    rows += self.con.execute(
                        f"SELECT {cols} FROM corp WHERE pref=? AND core LIKE ? LIMIT 40",
                        (pref, "%" + bg + "%")).fetchall()
                else:
                    rows += self.con.execute(
                        f"SELECT {cols} FROM corp WHERE core LIKE ? LIMIT 40",
                        ("%" + bg + "%",)).fetchall()
        # メールドメイン（例: acme）からの英字商号候補も追加
        if domain and len(domain) >= 3 and self.fts:
            try:
                rows += self.con.execute(
                    "SELECT c.number,c.name,c.pref,c.city,c.name_en,c.furigana FROM corp_fts f "
                    "JOIN corp c ON c.id=f.rowid WHERE corp_fts MATCH ? ORDER BY rank LIMIT 30",
                    ('"' + domain.replace('"', '""') + '"',)).fetchall()
            except sqlite3.OperationalError:
                pass
        seen, out = set(), []
        for r in rows:
            if r[0] in seen:
                continue
            seen.add(r[0])
            out.append(dict(number=r[0], name=r[1], pref=r[2], city=r[3],
                            name_en=r[4], furigana=r[5] if len(r) > 5 else ""))
        return out
