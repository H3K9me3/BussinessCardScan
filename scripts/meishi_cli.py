"""コマンドライン版（画面なしで一括処理・診断に使う）。

  python scripts/meishi_cli.py diag                         … OCRエンジン・辞書の状態確認
  python scripts/meishi_cli.py ocr スキャン.pdf 画像.png ...   … 切り出し→OCR→DB登録
  python scripts/meishi_cli.py export 出力.xlsx               … .xlsx / .csv / .json / .vcf
  python scripts/meishi_cli.py dict-postal KEN_ALL.CSV [JIGYOSYO.CSV]
  python scripts/meishi_cli.py dict-corp 00_zenkoku_all_xxxx.zip
  python scripts/meishi_cli.py dump 画像.png                  … 名刺1枚のOCR行と振り分け結果を表示（DB登録しない）
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meishi.config import AppConfig  # noqa: E402
from meishi.db import Database  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("diag")
    p = sub.add_parser("ocr")
    p.add_argument("files", nargs="+")
    p.add_argument("--single", action="store_true", help="1ファイル=名刺1枚")
    p = sub.add_parser("export")
    p.add_argument("out")
    p = sub.add_parser("dict-postal")
    p.add_argument("files", nargs="+")
    p = sub.add_parser("dict-corp")
    p.add_argument("files", nargs="+")
    p = sub.add_parser("evaluate", help="確認済みの名刺を正解として、自動判定の精度を測る")
    p.add_argument("json", nargs="?", help="JSON出力ファイル（省略時はDB）")
    p = sub.add_parser("dump")
    p.add_argument("image")
    a = ap.parse_args()

    cfg = AppConfig.load()
    db = Database(cfg.db_path(), cfg.images_dir())

    if a.cmd == "diag":
        from meishi.ocr import engine_choices, create_engine
        from meishi.dictionaries import PostalDict, CorpDict
        print("データ:", cfg.data_path())
        print("主エンジン:", cfg.ocr_engine, "/ 副エンジン:", cfg.ocr_secondary_engine)
        for k, label in engine_choices():
            ok, why = create_engine(k, cfg).available()
            print(f"  {'OK ' if ok else 'NG '} {label} {why}")
        pd = PostalDict(cfg.postal_db_path())
        print("郵便番号辞書:", pd.con.execute("SELECT count(*) FROM postal").fetchone()[0] if pd.ok else "未取込")
        cd = CorpDict(cfg.corp_db_path())
        print("法人番号辞書:", cd.count() if cd.ok else "未取込", "(FTS)" if cd.fts else "")
        print("登録件数:", db.count(), " 未確認:", db.count("pending"))

    elif a.cmd == "ocr":
        from meishi.pipeline import Pipeline
        from meishi.imaging import load_pages_with_meta
        from meishi.detect import whole_image_quad
        pipe = Pipeline(cfg, db)
        probs = pipe.check()
        if probs:
            sys.exit("\n".join(probs))
        for f in a.files:
            for i, (page, meta) in enumerate(load_pages_with_meta(f)):
                quads = [whole_image_quad(page)] if a.single else pipe.detect(page, dpi=meta.get("dpi"))
                recs = pipe.process_page(page, quads, Path(f).name, i,
                                         progress=lambda d, t: print(f"  {d + 1}/{t}", end="\r"))
                thr = cfg.review_threshold
                for r in recs:
                    print(f"#{r.id} {r.get('company')} / {r.get('name')}  要確認{r.review_count(thr)}")

    elif a.cmd == "export":
        from meishi import export as ex
        out = Path(a.out)
        recs = db.list()
        fn = {".xlsx": lambda: ex.export_excel(recs, out, cfg.review_threshold),
              ".csv": lambda: ex.export_csv(recs, out), ".json": lambda: ex.export_json(recs, out),
              ".vcf": lambda: ex.export_vcard(recs, out)}.get(out.suffix.lower())
        if not fn:
            sys.exit("拡張子は .xlsx .csv .json .vcf のいずれか")
        fn()
        print(f"{len(recs)} 件 → {out}")

    elif a.cmd == "dict-postal":
        from meishi.dictionaries import build_postal_db
        print(build_postal_db(cfg.postal_db_path(), [Path(x) for x in a.files], print), "件")

    elif a.cmd == "dict-corp":
        from meishi.dictionaries import build_corp_db
        print(build_corp_db(cfg.corp_db_path(), [Path(x) for x in a.files], print), "件")

    elif a.cmd == "evaluate":
        from meishi.evaluate import evaluate, samples_from_records
        from meishi.dictionaries import PostalDict, CorpDict
        if a.json:
            from meishi.export import import_json
            recs = import_json(Path(a.json))
        else:
            recs = db.list()
        samples = samples_from_records(recs)
        if not samples:
            sys.exit("確認済みの名刺がありません（確認画面で確認済にした名刺が正解データになります）")
        r = evaluate(samples, cfg, PostalDict(cfg.postal_db_path()), CorpDict(cfg.corp_db_path()))
        print(f"評価した名刺: {len(samples)} 枚\n")
        print(r.report())

    elif a.cmd == "dump":
        from meishi.pipeline import Pipeline
        from meishi.imaging import imread
        pipe = Pipeline(cfg, db)
        rec = pipe.process_card(imread(a.image), Path(a.image).name, save=False)
        print("=== OCR行 ===")
        for l in rec.ocr_lines:
            print(l.bbox, l.confidence, l.text)
        print("=== 項目 ===")
        for k, fv in rec.fields.items():
            if fv.value or fv.raw:
                print(f"{k:10s} [{fv.status}:{fv.confidence:.2f}] {fv.value}  raw={fv.raw}  {fv.messages}  候補={fv.candidates}")


if __name__ == "__main__":
    main()
