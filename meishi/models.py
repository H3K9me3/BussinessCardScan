"""データモデル定義。

すべての処理モジュールはこのモデルを介してデータを受け渡す。
- OcrLine     : OCRエンジンが返す1行分の結果
- FieldValue  : 1項目（会社名・氏名など）の値と、その信頼度・補正履歴
- CardRecord  : 名刺1枚分のレコード（DB保存単位）
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional
import datetime as _dt

# 項目キー（DBの列名・JSONのキー・Excelの列順を兼ねる）
FIELD_KEYS: list[str] = [
    "company", "department", "title", "name", "name_kana", "name_en",
    "email", "tel", "fax", "mobile", "zip", "address", "url",
]

FIELD_LABELS: dict[str, str] = {
    "company": "会社名",
    "department": "部署",
    "title": "役職",
    "name": "氏名",
    "name_kana": "氏名(カナ)",
    "name_en": "氏名(英字)",
    "email": "メール",
    "tel": "電話",
    "fax": "FAX",
    "mobile": "携帯",
    "zip": "郵便番号",
    "address": "住所",
    "url": "URL",
}

# 補助項目（OCR対象外・手入力）
EXTRA_KEYS: list[str] = ["corporate_number", "exchanged_on", "tags", "note"]
EXTRA_LABELS: dict[str, str] = {
    "corporate_number": "法人番号",
    "exchanged_on": "交換日",
    "tags": "タグ",
    "note": "メモ",
}

# 項目の状態。UIの色分けと「要確認」判定に使う。
STATUS_EMPTY = "empty"          # 値なし
STATUS_OK = "ok"                # 書式OK（辞書照合はしていない／できない）
STATUS_VERIFIED = "verified"    # 辞書・他項目との照合で裏付けあり
STATUS_CORRECTED = "corrected"  # 自動補正した（元のOCR結果は raw に残る）
STATUS_WARNING = "warning"      # 怪しい（信頼度低・照合不一致など）
STATUS_ERROR = "error"          # 書式不正
STATUS_MANUAL = "manual"        # 人が編集・確認した

STATUS_RANK = {  # 「良い」順。アンサンブル時の採用判定に使う
    STATUS_MANUAL: 6, STATUS_VERIFIED: 5, STATUS_OK: 4, STATUS_CORRECTED: 3,
    STATUS_WARNING: 2, STATUS_ERROR: 1, STATUS_EMPTY: 0,
}

REVIEW_PENDING = "pending"      # 未確認
REVIEW_CONFIRMED = "confirmed"  # 確認済


@dataclass
class OcrLine:
    text: str
    bbox: tuple[int, int, int, int]  # x, y, w, h（名刺画像座標）
    confidence: Optional[float] = None  # 0.0〜1.0。エンジンが返さない場合は None
    engine: str = ""

    def to_dict(self) -> dict:
        return {"text": self.text, "bbox": list(self.bbox),
                "confidence": self.confidence, "engine": self.engine}

    @staticmethod
    def from_dict(d: dict) -> "OcrLine":
        return OcrLine(d.get("text", ""), tuple(d.get("bbox", (0, 0, 0, 0))),
                       d.get("confidence"), d.get("engine", ""))


@dataclass
class FieldValue:
    value: str = ""
    raw: str = ""                      # 補正前のOCR文字列
    confidence: float = 0.0            # 0.0〜1.0（OCR信頼度×検証結果）
    status: str = STATUS_EMPTY
    messages: list[str] = field(default_factory=list)   # 補正・警告の説明
    candidates: list[str] = field(default_factory=list)  # 候補値（UIのプルダウン）
    bbox: Optional[tuple[int, int, int, int]] = None

    def set(self, value: str, status: str, message: str = "") -> None:
        self.value = value
        self.status = status
        if message:
            self.messages.append(message)

    def add_candidate(self, v: str) -> None:
        if v and v != self.value and v not in self.candidates:
            self.candidates.append(v)

    def needs_review(self, threshold: float) -> bool:
        if self.status == STATUS_EMPTY:
            return False
        if self.status in (STATUS_WARNING, STATUS_ERROR, STATUS_CORRECTED):
            return True
        if self.status in (STATUS_MANUAL, STATUS_VERIFIED):
            return False
        return self.confidence < threshold

    def to_dict(self) -> dict:
        d = asdict(self)
        d["bbox"] = list(self.bbox) if self.bbox else None
        return d

    @staticmethod
    def from_dict(d: dict) -> "FieldValue":
        fv = FieldValue()
        for k in ("value", "raw", "confidence", "status", "messages", "candidates"):
            if k in d and d[k] is not None:
                setattr(fv, k, d[k])
        fv.bbox = tuple(d["bbox"]) if d.get("bbox") else None
        return fv


def _now() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


@dataclass
class CardRecord:
    id: Optional[int] = None
    fields: dict[str, FieldValue] = field(
        default_factory=lambda: {k: FieldValue() for k in FIELD_KEYS})
    extras: dict[str, str] = field(default_factory=lambda: {k: "" for k in EXTRA_KEYS})
    ocr_lines: list[OcrLine] = field(default_factory=list)
    review_status: str = REVIEW_PENDING
    image_path: str = ""        # 切り出した名刺画像（data/images 配下の相対パス）
    source_file: str = ""       # 取込元ファイル名（パスではなくファイル名のみ）
    source_page: int = 0
    duplicate_of: Optional[int] = None
    separate: bool = False      # メールが一致しても別人として登録する（ユーザーが選んだ場合）
    history: list = field(default_factory=list)   # 更新履歴 [{date, source, changes:[{field,old,new}], old_image}]
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def get(self, key: str) -> str:
        if key in self.fields:
            return self.fields[key].value
        return self.extras.get(key, "")

    def flat(self) -> dict[str, str]:
        """表示・出力用のフラットな辞書。"""
        d = {k: self.fields[k].value for k in FIELD_KEYS}
        d.update({k: self.extras.get(k, "") for k in EXTRA_KEYS})
        return d

    def review_count(self, threshold: float) -> int:
        return sum(1 for f in self.fields.values() if f.needs_review(threshold))

    def to_dict(self, include_meta: bool = True) -> dict:
        d = {
            "id": self.id,
            "review_status": self.review_status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "source_file": self.source_file,
            "source_page": self.source_page,
            "image_path": self.image_path,
            "duplicate_of": self.duplicate_of,
            **self.flat(),
        }
        if include_meta:
            d["_fields"] = {k: v.to_dict() for k, v in self.fields.items()}
            d["_ocr_lines"] = [l.to_dict() for l in self.ocr_lines]
            d["_history"] = self.history
            d["_separate"] = self.separate
        return d

    @staticmethod
    def from_dict(d: dict) -> "CardRecord":
        r = CardRecord()
        r.id = d.get("id")
        r.review_status = d.get("review_status", REVIEW_PENDING)
        r.created_at = d.get("created_at") or _now()
        r.updated_at = d.get("updated_at") or _now()
        r.source_file = d.get("source_file", "")
        r.source_page = d.get("source_page", 0) or 0
        r.image_path = d.get("image_path", "")
        r.duplicate_of = d.get("duplicate_of")
        meta = d.get("_fields") or {}
        for k in FIELD_KEYS:
            if k in meta:
                r.fields[k] = FieldValue.from_dict(meta[k])
            r.fields[k].value = d.get(k, r.fields[k].value) or ""
            if r.fields[k].value and r.fields[k].status == STATUS_EMPTY:
                r.fields[k].status = STATUS_OK
        for k in EXTRA_KEYS:
            r.extras[k] = d.get(k, "") or ""
        r.ocr_lines = [OcrLine.from_dict(x) for x in d.get("_ocr_lines", [])]
        r.history = list(d.get("_history") or [])
        r.separate = bool(d.get("_separate"))
        return r
