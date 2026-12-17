"""SQLite による名刺データベース。

テーブル cards:
  - 項目ごとの列（検索・一覧表示・Excel出力用）
  - meta_json 列に、項目ごとの信頼度・補正履歴・OCR行データを JSON で保持
名刺画像そのものは data/images/ にPNGで保存し、image_path に相対パスを持つ。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Optional

from .models import (CardRecord, FieldValue, OcrLine, FIELD_KEYS, EXTRA_KEYS,
                     REVIEW_CONFIRMED, REVIEW_PENDING, STATUS_MANUAL, _now)
from .textnorm import company_key, registrable_domain, nfkc
from .validate import LearnedData

COLS = FIELD_KEYS + EXTRA_KEYS
SCHEMA_VERSION = 1


class Database:
    def __init__(self, path: Path, images_root: Path):
        self.path = Path(path)
        self.images_root = Path(images_root)
        self.con = sqlite3.connect(self.path, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self._init()

    def _init(self):
        cols = ",\n".join(f"{c} TEXT DEFAULT ''" for c in COLS)
        self.con.executescript(f"""
            CREATE TABLE IF NOT EXISTS cards(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT, updated_at TEXT,
                review_status TEXT DEFAULT '{REVIEW_PENDING}',
                source_file TEXT DEFAULT '', source_page INTEGER DEFAULT 0,
                image_path TEXT DEFAULT '', duplicate_of INTEGER,
                {cols},
                meta_json TEXT DEFAULT '{{}}'
            );
            CREATE INDEX IF NOT EXISTS idx_cards_email ON cards(email);
            CREATE INDEX IF NOT EXISTS idx_cards_company ON cards(company);
            CREATE INDEX IF NOT EXISTS idx_cards_status ON cards(review_status);
            CREATE TABLE IF NOT EXISTS app_meta(key TEXT PRIMARY KEY, value TEXT);
        """)
        self.con.execute("INSERT OR IGNORE INTO app_meta VALUES('schema_version', ?)",
                         (str(SCHEMA_VERSION),))
        # 将来の列追加に備えたマイグレーション（無い列を足す）
        have = {r[1] for r in self.con.execute("PRAGMA table_info(cards)")}
        for c in COLS:
            if c not in have:
                self.con.execute(f"ALTER TABLE cards ADD COLUMN {c} TEXT DEFAULT ''")
        self.con.commit()

    # ---------- 変換 ----------
    def _row_to_record(self, row: sqlite3.Row) -> CardRecord:
        r = CardRecord()
        r.id = row["id"]
        r.created_at, r.updated_at = row["created_at"], row["updated_at"]
        r.review_status = row["review_status"]
        r.source_file, r.source_page = row["source_file"], row["source_page"]
        r.image_path, r.duplicate_of = row["image_path"], row["duplicate_of"]
        meta = json.loads(row["meta_json"] or "{}")
        fmeta = meta.get("fields", {})
        for k in FIELD_KEYS:
            fv = FieldValue.from_dict(fmeta[k]) if k in fmeta else FieldValue()
            fv.value = row[k] or ""
            r.fields[k] = fv
        for k in EXTRA_KEYS:
            r.extras[k] = row[k] or ""
        r.ocr_lines = [OcrLine.from_dict(x) for x in meta.get("ocr_lines", [])]
        r.history = list(meta.get("history") or [])
        r.separate = bool(meta.get("separate"))
        return r

    @staticmethod
    def _meta(rec: CardRecord) -> str:
        return json.dumps({"fields": {k: v.to_dict() for k, v in rec.fields.items()},
                           "ocr_lines": [l.to_dict() for l in rec.ocr_lines],
                           "history": rec.history, "separate": rec.separate}, ensure_ascii=False)

    # ---------- CRUD ----------
    def insert(self, rec: CardRecord) -> int:
        rec.created_at = rec.created_at or _now()
        rec.updated_at = _now()
        flat = rec.flat()
        names = ["created_at", "updated_at", "review_status", "source_file", "source_page",
                 "image_path", "duplicate_of"] + COLS + ["meta_json"]
        vals = [rec.created_at, rec.updated_at, rec.review_status, rec.source_file, rec.source_page,
                rec.image_path, rec.duplicate_of] + [flat[c] for c in COLS] + [self._meta(rec)]
        cur = self.con.execute(
            f"INSERT INTO cards({','.join(names)}) VALUES ({','.join('?' * len(names))})", vals)
        self.con.commit()
        rec.id = cur.lastrowid
        return rec.id

    def update(self, rec: CardRecord) -> None:
        rec.updated_at = _now()
        flat = rec.flat()
        sets = ["updated_at=?", "review_status=?", "duplicate_of=?", "image_path=?"] + \
               [f"{c}=?" for c in COLS] + ["meta_json=?"]
        vals = [rec.updated_at, rec.review_status, rec.duplicate_of, rec.image_path] + \
               [flat[c] for c in COLS] + [self._meta(rec), rec.id]
        self.con.execute(f"UPDATE cards SET {','.join(sets)} WHERE id=?", vals)
        self.con.commit()

    def get(self, id_: int) -> Optional[CardRecord]:
        row = self.con.execute("SELECT * FROM cards WHERE id=?", (id_,)).fetchone()
        return self._row_to_record(row) if row else None

    def delete(self, id_: int, delete_image: bool = True) -> None:
        rec = self.get(id_)
        self.con.execute("DELETE FROM cards WHERE id=?", (id_,))
        self.con.execute("UPDATE cards SET duplicate_of=NULL WHERE duplicate_of=?", (id_,))
        self.con.commit()
        if rec and delete_image and rec.image_path:
            p = self.images_root / rec.image_path
            if p.exists():
                p.unlink()

    def list(self, search: str = "", status: Optional[str] = None) -> list[CardRecord]:
        sql = "SELECT * FROM cards"
        where, args = [], []
        if status:
            where.append("review_status=?")
            args.append(status)
        for word in nfkc(search).split():
            where.append("(" + " OR ".join(f"{c} LIKE ?" for c in COLS) + ")")
            args += [f"%{word}%"] * len(COLS)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC"
        return [self._row_to_record(r) for r in self.con.execute(sql, args)]

    def count(self, status: Optional[str] = None) -> int:
        if status:
            return self.con.execute("SELECT count(*) FROM cards WHERE review_status=?", (status,)).fetchone()[0]
        return self.con.execute("SELECT count(*) FROM cards").fetchone()[0]

    # ---------- 重複・統合 ----------
    def find_email_match(self, email: str, exclude_id: Optional[int] = None) -> Optional[int]:
        """同じメールアドレスの登録済み名刺（大文字小文字は区別しない）。確認済みを優先し、最も新しいもの。"""
        e = (email or "").strip().lower()
        if not e or "@" not in e:
            return None
        row = self.con.execute(
            "SELECT id FROM cards WHERE lower(email)=? AND id<>? "
            "ORDER BY (review_status=?) DESC, updated_at DESC LIMIT 1",
            (e, exclude_id or -1, REVIEW_CONFIRMED)).fetchone()
        return row[0] if row else None

    def find_duplicates(self, rec: CardRecord) -> list[tuple[int, str]]:
        out = []
        m = self.find_email_match(rec.get("email"), rec.id)
        if m:
            out.append((m, "メールが同じ"))
        n, c = rec.get("name").replace(" ", ""), rec.get("company")
        if n and c:
            for row in self.con.execute(
                    "SELECT id, company FROM cards WHERE replace(name,' ','')=? AND id<>?", (n, rec.id or -1)):
                if company_key(row[1]) == company_key(c) and all(row[0] != x[0] for x in out):
                    out.append((row[0], "氏名と会社名が同じ"))
        return out

    @staticmethod
    def diff(src: CardRecord, dst: CardRecord) -> list[tuple[str, str, str]]:
        """src（新しい名刺）で dst（既存）を更新したときに変わる項目 [(項目キー, 旧, 新)]。空欄は既存値を残す。"""
        out = []
        for k in FIELD_KEYS:
            new, old = src.fields[k].value, dst.fields[k].value
            if new and new.replace(" ", "") != old.replace(" ", ""):
                out.append((k, old, new))
        return out

    def merge_into(self, src: CardRecord, dst_id: int) -> CardRecord:
        """src（新しい名刺）の内容で dst（既存）を更新し、src を削除する。
        異動・昇進で部署や役職が変わった名刺の取り込みを想定。空欄は既存値を残し、変更点は履歴に残す。"""
        dst = self.get(dst_id)
        changes = self.diff(src, dst)
        for k, old, new in changes:
            dst.fields[k] = src.fields[k]
        if src.extras.get("exchanged_on"):
            dst.extras["exchanged_on"] = src.extras["exchanged_on"]      # 最新の交換日
        for k in ("corporate_number", "tags"):
            if src.extras.get(k) and not dst.extras.get(k):
                dst.extras[k] = src.extras[k]
        note = src.extras.get("note", "")
        if note and note not in dst.extras.get("note", ""):
            dst.extras["note"] = (dst.extras.get("note", "") + "\n" + note).strip()
        old_img = dst.image_path
        if src.image_path:
            dst.image_path = src.image_path           # 新しい名刺の画像に差し替え（旧画像は履歴から参照できる）
        dst.history.append({
            "date": _now(), "source": src.source_file,
            "changes": [{"field": k, "old": o, "new": n} for k, o, n in changes],
            "old_image": old_img if src.image_path and old_img != src.image_path else "",
        })
        dst.review_status = src.review_status
        dst.duplicate_of = None
        self.update(dst)
        if src.id:
            self.delete(src.id, delete_image=False)
        return dst

    # ---------- 学習データ ----------
    def learned(self) -> LearnedData:
        ld = LearnedData()
        for row in self.con.execute(
                "SELECT company, corporate_number, email, name FROM cards WHERE review_status=?",
                (REVIEW_CONFIRMED,)):
            comp, num, email, name = row
            if comp:
                ld.companies[company_key(comp)] = (comp, num or "")
            if email and "@" in email:
                if comp:
                    ld.domain_company.setdefault(registrable_domain(email.split("@")[1]), comp)
                ld.email_person[email] = (name or "", comp or "")
        # フリーメール等は会社の推定に使わない
        for d in ("gmail.com", "yahoo.co.jp", "outlook.com", "hotmail.com", "icloud.com",
                  "outlook.jp", "docomo.ne.jp", "ezweb.ne.jp", "softbank.ne.jp", "me.com"):
            ld.domain_company.pop(d, None)
        return ld

    def close(self):
        self.con.close()


def mark_confirmed(rec: CardRecord) -> None:
    """確認済みにする。人が確認した項目は status=manual（＝信頼できる）とする。"""
    rec.review_status = REVIEW_CONFIRMED
    for fv in rec.fields.values():
        if fv.value:
            fv.status = STATUS_MANUAL
            fv.confidence = 1.0
