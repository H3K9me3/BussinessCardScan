"""精度評価: 正解付きのOCR行データに parse→validate をかけ、項目ごとの正解率と
「見逃し（間違っているのに要確認になっていない）」を数える。

使い方:
  python scripts/meishi_cli.py evaluate                → DBの確認済み名刺を正解として評価
  python scripts/meishi_cli.py evaluate 名刺一覧.json   → JSON出力（確認済みのみ）を正解として評価
確認済みの名刺が増えるほど、補正ルールを変えたときの改善・悪化を正確に測れる。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .models import FIELD_KEYS, FIELD_LABELS, OcrLine
from .parse import parse_lines
from .validate import Validator


def norm(k: str, v: str) -> str:
    """比較用の正規化（空白・全半角・ハイフンの違いは誤りとみなさない）。"""
    v = unicodedata.normalize("NFKC", v or "").strip()
    v = re.sub(r"\s+", "", v)
    if k == "url":
        v = re.sub(r"^https?://", "", v.lower()).rstrip("/")
    if k == "email":
        v = v.lower()
    return v


@dataclass
class EvalResult:
    total: dict = field(default_factory=lambda: {k: 0 for k in FIELD_KEYS})
    correct: dict = field(default_factory=lambda: {k: 0 for k in FIELD_KEYS})
    flagged_wrong: dict = field(default_factory=lambda: {k: 0 for k in FIELD_KEYS})
    silent_wrong: list = field(default_factory=list)   # (カードID, 項目, 正解, 出力)
    flagged_right: int = 0

    def cards_perfect(self, n_cards: int) -> int:
        bad = {c for c, *_ in self.silent_wrong} | self._flag_cards
        return n_cards - len(bad)

    _flag_cards: set = field(default_factory=set)

    def report(self) -> str:
        lines = ["項目           正解率      誤り(要確認で検出)  見逃し"]
        for k in FIELD_KEYS:
            t = self.total[k]
            if not t:
                continue
            c = self.correct[k]
            sw = sum(1 for x in self.silent_wrong if x[1] == k)
            lines.append(f"{FIELD_LABELS[k]:<10}{c:>4}/{t:<4} {c / t:6.1%}   {self.flagged_wrong[k]:>4}             {sw:>4}")
        tt, cc = sum(self.total.values()), sum(self.correct.values())
        lines.append(f"{'合計':<10}{cc:>4}/{tt:<4} {cc / tt:6.1%}   {sum(self.flagged_wrong.values()):>4}"
                     f"             {len(self.silent_wrong):>4}")
        lines.append(f"正しいのに要確認になった項目: {self.flagged_right}")
        if self.silent_wrong:
            lines.append("\n■ 見逃し（間違っているのに要確認になっていない）")
            for cid, k, truth, got in self.silent_wrong:
                lines.append(f"  #{cid} {FIELD_LABELS[k]}: 正解「{truth}」 出力「{got}」")
        return "\n".join(lines)


def evaluate(samples: list[tuple[object, list[OcrLine], dict]], cfg, postal=None, corp=None,
             learned=None, threshold: float | None = None) -> EvalResult:
    """samples: (カードID, OCR行, 正解dict{項目: 値})"""
    thr = cfg.review_threshold if threshold is None else threshold
    v = Validator(cfg, postal, corp, learned)
    res = EvalResult()
    for cid, lines, truth in samples:
        f = parse_lines(lines)
        v.run(f)
        for k in FIELD_KEYS:
            t = truth.get(k, "")
            got = f[k].value
            if not t and not got:
                continue
            res.total[k] += 1
            ok = norm(k, t) == norm(k, got)
            flagged = f[k].needs_review(thr) or (not got and bool(t))
            if ok:
                res.correct[k] += 1
                res.flagged_right += flagged and bool(got)
            elif flagged and got:
                res.flagged_wrong[k] += 1
                res._flag_cards.add(cid)
            else:
                res.silent_wrong.append((cid, k, t, got))
    return res


def samples_from_records(records) -> list:
    """確認済みの名刺（人が直した値＝正解）と、保存されているOCR行から評価データを作る。"""
    from .models import REVIEW_CONFIRMED
    out = []
    for r in records:
        if r.review_status != REVIEW_CONFIRMED or not r.ocr_lines:
            continue
        lines = [l for l in r.ocr_lines if "+reocr" not in (l.engine or "")] + \
                [l for l in r.ocr_lines if "+reocr" in (l.engine or "")]
        out.append((r.id, lines, {k: r.fields[k].value for k in FIELD_KEYS}))
    return out


@dataclass
class ScanEvalResult:
    """スキャン画像1ページ分のエンドツーエンド評価結果（検出数・向き・項目別正解率）。"""
    expected_cards: int
    detected_cards: int
    matched_cards: int
    upright_cards: int
    field_total: int
    field_correct: int
    per_field: dict = field(default_factory=dict)

    def report(self) -> str:
        acc = (self.field_correct / self.field_total) if self.field_total else 0.0
        return (f"検出: {self.detected_cards}/{self.expected_cards}  "
                f"照合: {self.matched_cards}/{self.expected_cards}  "
                f"正立: {self.upright_cards}/{self.detected_cards}  "
                f"項目精度: {self.field_correct}/{self.field_total} ({acc:.1%})")


def evaluate_scan_page(image_path, truths: list[dict], pipeline,
                       match_key: str = "tel") -> ScanEvalResult:
    """スキャン画像（PNG/TIFF等）に対し load_pages_with_meta → detect → process_page を実行し、
    検出枚数・正立枚数・項目別正解率を集計する。"""
    from .imaging import load_pages_with_meta
    page, meta = load_pages_with_meta(image_path)[0]
    quads = pipeline.detect(page, dpi=meta.get("dpi"))
    recs = pipeline.process_page(page, quads, str(image_path), 0, dpi=meta.get("dpi"))
    upright = sum(
        1 for r in recs
        if r.ocr_lines and sum(1 for l in r.ocr_lines if l.bbox[2] >= l.bbox[3] * 0.9) >= len(r.ocr_lines) * 0.7
    )
    # 電話番号（数字のみ）またはメール等で正解レコードと突き合わせる
    def _key_val(d_or_rec, k: str) -> str:
        v = d_or_rec.get(k, "") if isinstance(d_or_rec, dict) else d_or_rec.get(k)
        return re.sub(r"\D", "", v) if k in ("tel", "fax", "mobile", "zip") else norm(k, v)

    used: set[int] = set()
    matched = total = correct = 0
    per_field = {k: [0, 0] for k in FIELD_KEYS}
    for r in recs:
        rv = _key_val(r, match_key)
        ti = next((i for i, t in enumerate(truths) if i not in used and rv and _key_val(t, match_key) == rv), None)
        if ti is None:
            re_mail = _key_val(r, "email")
            ti = next((i for i, t in enumerate(truths) if i not in used and re_mail and _key_val(t, "email") == re_mail), None)
        if ti is None:
            continue
        used.add(ti)
        matched += 1
        tr = truths[ti]
        for k in FIELD_KEYS:
            tv, gv = tr.get(k, ""), r.get(k)
            if not tv and not gv:
                continue
            total += 1
            per_field[k][1] += 1
            if norm(k, tv) == norm(k, gv):
                correct += 1
                per_field[k][0] += 1
    return ScanEvalResult(len(truths), len(quads), matched, upright, total, correct, per_field)

