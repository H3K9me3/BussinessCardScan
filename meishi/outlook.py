"""Outlook 連絡先への取り込み用データ（Outlook 用 CSV）。

方針: アプリから Outlook を直接操作しない。CSV を作り、ユーザーが Outlook の
［連絡先のインポート］で取り込む（何が入るかを人が確認でき、Outlook 側の操作で完結する）。
  - 新しい Outlook / Outlook on the web: 連絡先 →［連絡先を管理］→［連絡先のインポート］
  - クラシック版: ファイル → 開く/エクスポート → インポート/エクスポート → テキスト ファイル (カンマ区切り)
列名は Outlook 標準の英語名。項目の対応は to_contact() と CSV_COLUMNS に集約してある。
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .models import CardRecord
from .textnorm import PREFECTURES


# ---------------- 項目の分解 ----------------
def split_name(full: str) -> tuple[str, str]:
    """「山田 太郎」→（山田, 太郎）。空白が無い場合は全体を姓に入れる（確認画面で空白を入れれば分かれる）。"""
    parts = (full or "").replace("\u3000", " ").split()
    if len(parts) >= 2:
        return parts[0], " ".join(parts[1:])
    return (parts[0] if parts else ""), ""


def split_name_en(full: str) -> tuple[str, str]:
    """「Taro Yamada」→（Yamada, Taro）。「YAMADA Taro」のように姓が大文字なら先頭を姓とみなす。"""
    parts = (full or "").split()
    if len(parts) < 2:
        return (parts[0] if parts else ""), ""
    if parts[0].isupper() and not parts[-1].isupper():
        return parts[0].capitalize(), " ".join(parts[1:])
    return parts[-1], " ".join(parts[:-1])


_CITY_RE = re.compile(r"^(.+?郡.+?[町村]|.+?市.+?区|.+?[市区町村])")


def split_address(addr: str) -> tuple[str, str, str]:
    """住所 →（都道府県, 市区町村, 以降）。分けられない部分は「以降」に残す。"""
    a = (addr or "").strip()
    pref = next((p for p in PREFECTURES if a.startswith(p)), "")
    rest = a[len(pref):]
    m = _CITY_RE.match(rest)
    if m and len(m.group(1)) <= 12:
        return pref, m.group(1), rest[m.end():].strip()
    return pref, "", rest.strip()


@dataclass
class ContactData:
    """Outlook の ContactItem のプロパティ名 → 値。"""
    props: dict[str, str]
    categories: str
    note: str
    email: str
    image_path: Optional[Path]


def to_contact(rec: CardRecord, images_root: Optional[Path] = None) -> ContactData:
    g = rec.get
    last, first = split_name(g("name"))
    ylast, yfirst = split_name(g("name_kana"))
    pref, city, street = split_address(g("address"))
    if not last and g("name_en"):
        last, first = split_name_en(g("name_en"))
    props = {
        "LastName": last, "FirstName": first,
        "YomiLastName": ylast, "YomiFirstName": yfirst,
        "CompanyName": g("company"), "Department": g("department"), "JobTitle": g("title"),
        "Email1Address": g("email"),
        "BusinessTelephoneNumber": g("tel"), "BusinessFaxNumber": g("fax"),
        "MobileTelephoneNumber": g("mobile"),
        "BusinessAddressPostalCode": g("zip"), "BusinessAddressState": pref,
        "BusinessAddressCity": city, "BusinessAddressStreet": street,
        "BusinessAddressCountry": "日本" if (pref or g("zip")) else "",
        "BusinessHomePage": g("url"),
    }
    if g("name_en"):
        props["NickName"] = g("name_en")   # 英字表記はニックネーム欄に入れる（検索でヒットさせるため）
    note_lines = []
    if g("exchanged_on"):
        note_lines.append(f"名刺交換日: {g('exchanged_on')}")
    if g("corporate_number"):
        note_lines.append(f"法人番号: {g('corporate_number')}")
    if g("note"):
        note_lines.append(g("note"))
    note_lines.append(f"（名刺スキャナ #{rec.id} から取り込み）")
    cats = ", ".join(t.strip() for t in re.split(r"[,、，]", g("tags")) if t.strip())
    img = None
    if images_root and rec.image_path:
        p = Path(images_root) / rec.image_path
        img = p if p.exists() else None
    return ContactData({k: v for k, v in props.items() if v}, cats, "\n".join(note_lines), g("email"), img)


# ---------------- Outlook 用 CSV ----------------
CSV_COLUMNS = [  # (Outlook の標準列名, ContactItem のプロパティ or 特殊キー)
    ("First Name", "FirstName"), ("Last Name", "LastName"),
    ("Given Yomi", "YomiFirstName"), ("Surname Yomi", "YomiLastName"),
    ("Company", "CompanyName"), ("Department", "Department"), ("Job Title", "JobTitle"),
    ("Business Street", "BusinessAddressStreet"), ("Business City", "BusinessAddressCity"),
    ("Business State", "BusinessAddressState"), ("Business Postal Code", "BusinessAddressPostalCode"),
    ("Business Country/Region", "BusinessAddressCountry"),
    ("Business Phone", "BusinessTelephoneNumber"), ("Business Fax", "BusinessFaxNumber"),
    ("Mobile Phone", "MobileTelephoneNumber"), ("E-mail Address", "Email1Address"),
    ("Web Page", "BusinessHomePage"), ("Nickname", "NickName"),
    ("Categories", "_categories"), ("Notes", "_note"),
]


def export_outlook_csv(records: list[CardRecord], path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, quoting=csv.QUOTE_ALL)
        w.writerow([c for c, _ in CSV_COLUMNS])
        for r in records:
            cd = to_contact(r)
            extra = {"_categories": cd.categories, "_note": cd.note}
            w.writerow([cd.props.get(k, extra.get(k, "")) for _, k in CSV_COLUMNS])
