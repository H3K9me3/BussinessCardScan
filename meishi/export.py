"""エクスポート／インポート（Excel・CSV・JSON・vCard）。"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .models import (CardRecord, FIELD_KEYS, FIELD_LABELS, EXTRA_KEYS, EXTRA_LABELS,
                     REVIEW_CONFIRMED)

EXPORT_KEYS = ["id", "review_status"] + FIELD_KEYS + EXTRA_KEYS + ["source_file", "created_at", "updated_at"]
EXPORT_LABELS = {"id": "ID", "review_status": "確認状態", "source_file": "取込元",
                 "created_at": "登録日時", "updated_at": "更新日時", **FIELD_LABELS, **EXTRA_LABELS}
STATUS_JA = {"pending": "未確認", "confirmed": "確認済"}


def _row(rec: CardRecord) -> dict:
    d = rec.to_dict(include_meta=False)
    d["review_status"] = STATUS_JA.get(d["review_status"], d["review_status"])
    return {k: d.get(k, "") for k in EXPORT_KEYS}


def export_json(records: list[CardRecord], path: Path, include_meta: bool = True) -> None:
    data = {"format": "meishi-scanner", "version": 1,
            "records": [r.to_dict(include_meta=include_meta) for r in records]}
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def import_json(path: Path) -> list[CardRecord]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data["records"] if isinstance(data, dict) else data
    out = []
    for d in items:
        r = CardRecord.from_dict(d)
        r.id = None
        out.append(r)
    return out


def export_csv(records: list[CardRecord], path: Path) -> None:
    # Excelで文字化けしないよう UTF-8 BOM 付き
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow([EXPORT_LABELS[k] for k in EXPORT_KEYS])
        for r in records:
            row = _row(r)
            w.writerow([row[k] for k in EXPORT_KEYS])


def export_excel(records: list[CardRecord], path: Path, highlight_threshold: float | None = 0.8) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.comments import Comment
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "名刺一覧"
    header_fill = PatternFill("solid", fgColor="1F3A5F")
    review_fill = PatternFill("solid", fgColor="FFF2CC")
    error_fill = PatternFill("solid", fgColor="F8CBAD")
    ws.append([EXPORT_LABELS[k] for k in EXPORT_KEYS])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = header_fill
        c.alignment = Alignment(vertical="center")
    for r in records:
        row = _row(r)
        ws.append([row[k] for k in EXPORT_KEYS])
        if highlight_threshold is None:
            continue
        excel_row = ws.max_row
        for ci, k in enumerate(EXPORT_KEYS, start=1):
            if k in r.fields and r.fields[k].needs_review(highlight_threshold):
                cell = ws.cell(row=excel_row, column=ci)
                cell.fill = error_fill if r.fields[k].status == "error" else review_fill
                if r.fields[k].messages:
                    cell.comment = Comment("\n".join(r.fields[k].messages[-3:]), "名刺OCR")
        if r.get("email"):
            ci = EXPORT_KEYS.index("email") + 1
            ws.cell(row=excel_row, column=ci).hyperlink = f"mailto:{r.get('email')}"
    widths = {"id": 6, "review_status": 9, "company": 30, "department": 26, "title": 14,
              "name": 14, "name_kana": 16, "name_en": 18, "email": 30, "tel": 15, "fax": 15,
              "mobile": 15, "zip": 10, "address": 44, "url": 28, "corporate_number": 15,
              "exchanged_on": 11, "tags": 14, "note": 24, "source_file": 18,
              "created_at": 19, "updated_at": 19}
    for i, k in enumerate(EXPORT_KEYS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(k, 14)
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = ws.dimensions

    # 凡例シート
    lg = wb.create_sheet("凡例")
    lg.append(["色", "意味"])
    lg.append(["", "要確認（自動補正した／信頼度が低い／照合で不一致）"])
    lg["A2"].fill = review_fill
    lg.append(["", "書式エラー（メール・電話番号などの形式が不正）"])
    lg["A3"].fill = error_fill
    lg.append(["", "セルのコメントに補正内容・警告を記載"])
    lg.column_dimensions["B"].width = 60
    wb.save(path)


def _vesc(s: str) -> str:
    return (s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def vcard_text(r: CardRecord, compact: bool = False) -> str:
    """名刺1枚分の vCard 3.0。compact=True はQRコード用（メモ欄を省いて短くする）。
    iPhone の連絡先で読みがな（X-PHONETIC-*）と住所の分割（都道府県・市区町村）が効く形にしている。"""
    from .outlook import split_address, split_name
    g = r.get
    last, first = split_name(g("name"))
    out = ["BEGIN:VCARD", "VERSION:3.0",
           f"N:{_vesc(last)};{_vesc(first)};;;",
           f"FN:{_vesc(g('name') or g('name_en') or g('company'))}"]
    if g("name_kana"):
        kl, kf = split_name(g("name_kana"))
        out += [f"X-PHONETIC-LAST-NAME:{_vesc(kl)}"] + ([f"X-PHONETIC-FIRST-NAME:{_vesc(kf)}"] if kf else [])
    if g("company") or g("department"):
        out.append(f"ORG:{_vesc(g('company'))};{_vesc(g('department'))}")
    if g("title"):
        out.append(f"TITLE:{_vesc(g('title'))}")
    if g("email"):
        out.append(f"EMAIL;TYPE=INTERNET,WORK:{g('email')}")
    if g("tel"):
        out.append(f"TEL;TYPE=WORK,VOICE:{g('tel')}")
    if g("mobile"):
        out.append(f"TEL;TYPE=CELL:{g('mobile')}")
    if g("fax"):
        out.append(f"TEL;TYPE=WORK,FAX:{g('fax')}")
    if g("address") or g("zip"):
        pref, city, street = split_address(g("address"))
        out.append(f"ADR;TYPE=WORK:;;{_vesc(street)};{_vesc(city)};{_vesc(pref)};{_vesc(g('zip'))};日本")
    if g("url"):
        out.append(f"URL:{g('url')}")
    if not compact:
        note = "\n".join(x for x in (f"名刺交換日: {g('exchanged_on')}" if g("exchanged_on") else "",
                                      g("note")) if x)
        if note:
            out.append(f"NOTE:{_vesc(note)}")
    out.append("END:VCARD")
    return "\r\n".join(out) + "\r\n"


def export_vcard(records: list[CardRecord], path: Path) -> None:
    """vCard 3.0（Outlook・iPhone の連絡先に取り込める。複数件を1ファイルに）。"""
    Path(path).write_text("".join(vcard_text(r) for r in records), encoding="utf-8")
