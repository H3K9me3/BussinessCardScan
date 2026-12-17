"""コア処理のテスト（OCRエンジン不要。どのPCでも実行可）。

  実行:  python -m pytest -q tests
改修したら必ず実行し、すべて通ることを確認する。新しい補正ルールを足したら、ここにテストも足す。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from meishi.config import AppConfig  # noqa: E402
from meishi.models import OcrLine, CardRecord, STATUS_VERIFIED, STATUS_ERROR, FIELD_KEYS  # noqa: E402
from meishi import textnorm as tn  # noqa: E402
from meishi.parse import parse_lines  # noqa: E402
from meishi.validate import Validator, LearnedData  # noqa: E402
from meishi.dictionaries import build_postal_db, build_corp_db, PostalDict, CorpDict  # noqa: E402
from meishi.db import Database, mark_confirmed  # noqa: E402
from meishi.export import export_excel, export_csv, export_json, import_json, export_vcard  # noqa: E402

SAMPLES = ROOT / "tests" / "samples"


@pytest.fixture(scope="session", autouse=True)
def samples():
    if not (SAMPLES / "KEN_ALL_sample.csv").exists():
        import subprocess
        subprocess.check_call([sys.executable, str(ROOT / "tests" / "make_samples.py")], cwd=ROOT)


@pytest.fixture()
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("MEISHI_DATA_DIR", str(tmp_path))
    c = AppConfig()
    c.data_dir = str(tmp_path)
    build_postal_db(c.postal_db_path(), [SAMPLES / "KEN_ALL_sample.csv"])
    build_corp_db(c.corp_db_path(), [SAMPLES / "corp_sample.csv"])
    return c


def L(text, y, h=30, x=50, conf=None):
    return OcrLine(text, (x, y, len(text) * h, h), conf, "test")


# ---------------- 文字補正 ----------------
@pytest.mark.parametrize("src,exp", [
    ("加エ技術部", "加工技術部"), ("セ一ルス", "セールス"), ("東京都ハ王子市", "東京都八王子市"),
    ("協カ会社", "協力会社"), ("健一", "健一"), ("データセンター", "データセンター"),
])
def test_kana_kanji(src, exp):
    assert tn.fix_kana_kanji(src)[0] == exp


@pytest.mark.parametrize("src,exp", [
    ("TEL O3-l234-S678", "TEL 03-1234-5678"), ("０３－１２３４－５６７８", "03-1234-5678"),
    ("TEL 045-222-3333", "TEL 045-222-3333"),
])
def test_digits(src, exp):
    assert tn.fix_digits(src)[0] == exp


@pytest.mark.parametrize("src,exp", [
    ("E-mail: taro.yamada ＠ example.co.ip", "taro.yamada@example.co.jp"),
    ("hanako，sato@example，corn", "hanako.sato@example.com"),
    ("Mail：ABC@Example.Co.Jp", "abc@example.co.jp"),
])
def test_email(src, exp):
    assert tn.fix_email(src)[0] == exp
    assert tn.email_valid(exp)


def test_company_key():
    assert tn.company_key("㈱山田製作所") == tn.company_key("株式会社 山田製作所")
    assert tn.company_key("山田製作所(株)") != tn.company_key("(株)山田製作所")  # 前株/後株は区別


def test_terms():
    assert tn.fix_terms("品買保証部", ["品質保証"])[0] == "品質保証部"
    assert tn.fix_terms("技術開発本部電装設計部", tn.BUILTIN_TERMS)[0] == "技術開発本部電装設計部"


def test_address():
    assert tn.fix_address("神奈川 県藤沢市長後1ー2ー3 ABCビル SF")[0] == "神奈川県藤沢市長後1-2-3 ABCビル 5F"


# ---------------- 項目振り分け ----------------
def card_lines():
    return [
        L("株式会社サンプル精機", 40, 40),
        L("技術開発本部 電装設計部", 100),
        L("課長", 140),
        L("ヤマダ タロウ", 180, 20),
        L("山田 太郎", 210, 70),
        L("Taro Yamada", 230, 22, x=500),
        L("〒100-0005 東京都千代田区丸の内1-2-3 サンプルビル5F", 320, 26),
        L("TEL 03-1234-5678 FAX 03-1234-5679", 360, 26),
        L("携帯 090-1111-2222", 395, 26),
        L("E-mail: taro.yamada@example.co.jp", 430, 26),
        L("www.example.co.jp", 465, 26),
    ]


def test_parse_basic():
    f = parse_lines(card_lines())
    assert f["company"].value == "株式会社サンプル精機"
    assert f["department"].value == "技術開発本部 電装設計部"
    assert f["title"].value == "課長"
    assert f["name"].value == "山田 太郎"
    assert f["name_kana"].value == "ヤマダ タロウ"
    assert f["name_en"].value == "Taro Yamada"
    assert f["zip"].value == "100-0005"
    assert f["address"].value.startswith("東京都千代田区丸の内1-2-3")
    assert f["tel"].value == "03-1234-5678"
    assert f["fax"].value == "03-1234-5679"
    assert f["mobile"].value == "090-1111-2222"
    assert f["email"].value == "taro.yamada@example.co.jp"
    assert f["url"].value == "www.example.co.jp"


def test_parse_title_and_name_same_line():
    f = parse_lines([L("架空電子工業株式会社", 40), L("品質保証部 主任", 90), L("主査 佐藤 花子", 150, 60)])
    assert f["title"].value == "主任"
    assert "佐藤" in f["name"].value


def test_parse_ambiguous_dept_vs_name():
    # 「設計部」は小さい字なので部署、「阿部 一郎」が氏名
    f = parse_lines([L("株式会社テスト", 40), L("設計部", 90, 24), L("阿部 一郎", 140, 70)])
    assert f["name"].value == "阿部 一郎"
    assert f["department"].value == "設計部"


# ---------------- 補正・検証 ----------------
def test_validate_with_dicts(cfg):
    lines = card_lines()
    lines[0] = L("株式会社サンプル精磯", 40, 40)  # 誤認識（機→磯）
    lines[9] = L("E-mail: taro.yamada@example.co.ip", 430, 26)
    f = parse_lines(lines)
    v = Validator(cfg, PostalDict(cfg.postal_db_path()), CorpDict(cfg.corp_db_path()))
    extras = v.run(f)
    assert f["company"].value == "株式会社サンプル精機"
    assert f["company"].status == STATUS_VERIFIED
    assert extras["corporate_number"] == "9000000000001"
    assert f["email"].value == "taro.yamada@example.co.jp"
    assert f["email"].status == STATUS_VERIFIED
    assert f["zip"].status == STATUS_VERIFIED and f["address"].status == STATUS_VERIFIED


def test_validate_address_fix_by_zip(cfg):
    f = parse_lines([L("株式会社テスト", 40), L("〒460-0008 愛知県名古犀市中区栄3-4-5", 300)])
    Validator(cfg, PostalDict(cfg.postal_db_path()), CorpDict(cfg.corp_db_path())).run(f)
    assert f["address"].value == "愛知県名古屋市中区栄3-4-5"


def test_validate_phone_error(cfg):
    f = parse_lines([L("株式会社テスト", 40), L("TEL 03-1234-567", 300)])
    Validator(cfg).run(f)
    assert f["tel"].status != "ok"


def test_email_rebuild_at_from_url(cfg):
    f = parse_lines([L("株式会社テスト", 40), L("E-mail: taro.yamada©example.co.jp", 300),
                     L("www.example.co.jp", 340)])
    Validator(cfg).run(f)
    assert f["email"].value == "taro.yamada@example.co.jp"


def test_learned_company(cfg):
    ld = LearnedData(companies={tn.company_key("株式会社ほげ技研"): ("株式会社ほげ技研", "")},
                     domain_company={"example.co.jp": "株式会社ほげ技研"})
    f = parse_lines([L("株式会社ほげ枝研", 40), L("E-mail: a@example.co.jp", 300)])
    Validator(cfg, learned=ld).run(f)
    assert f["company"].value == "株式会社ほげ技研"


# ---------------- DB・出力 ----------------
def test_db_roundtrip_and_export(cfg, tmp_path):
    db = Database(cfg.db_path(), cfg.images_dir())
    f = parse_lines(card_lines())
    Validator(cfg).run(f)
    rec = CardRecord(fields=f, ocr_lines=card_lines(), source_file="x.png")
    db.insert(rec)
    got = db.get(rec.id)
    assert got.get("name") == "山田 太郎"
    assert got.fields["email"].status == f["email"].status
    assert db.list("サンプル 山田")[0].id == rec.id
    # 重複検出
    rec2 = CardRecord(fields=parse_lines(card_lines()))
    assert db.find_duplicates(rec2)
    mark_confirmed(got)
    db.update(got)
    assert "example.co.jp" in db.learned().domain_company
    recs = db.list()
    export_excel(recs, tmp_path / "a.xlsx")
    export_csv(recs, tmp_path / "a.csv")
    export_json(recs, tmp_path / "a.json")
    export_vcard(recs, tmp_path / "a.vcf")
    assert import_json(tmp_path / "a.json")[0].get("email") == "taro.yamada@example.co.jp"
    assert "BEGIN:VCARD" in (tmp_path / "a.vcf").read_text(encoding="utf-8")


# ---------------- 切り出し ----------------
@pytest.mark.parametrize("name,n", [("a4_scan_gray_bg.png", 6), ("a4_scan_dark_bg.png", 6),
                                    ("a3_scan_portrait.png", 18), ("a3_scan_landscape_dark.png", 16)])
def test_detect(name, n):
    from meishi.imaging import imread
    from meishi.detect import detect_cards
    if not (SAMPLES / name).exists():
        import subprocess
        subprocess.check_call([sys.executable, str(ROOT / "tests" / "make_samples.py")], cwd=ROOT)
    quads = detect_cards(imread(SAMPLES / name))
    assert len(quads) == n


def test_parse_address_next_line_with_space():
    f = parse_lines([L("株式会社テスト", 40), L("T 220-0012", 280), L("神奈川 県横浜市西区みなとみらい 2-3-4", 310)])
    assert f["zip"].value == "220-0012"
    assert f["address"].value.startswith("神奈川")


# ---------------- Outlook ----------------
def test_outlook_mapping(tmp_path):
    from meishi.outlook import split_name, split_name_en, split_address, to_contact, export_outlook_csv
    assert split_name("山田 太郎") == ("山田", "太郎")
    assert split_name_en("Taro Yamada") == ("Yamada", "Taro")
    assert split_name_en("YAMADA Taro") == ("Yamada", "Taro")
    assert split_address("東京都千代田区丸の内1-2-3 ビル5F") == ("東京都", "千代田区", "丸の内1-2-3 ビル5F")
    assert split_address("神奈川県横浜市西区みなとみらい2-3-4")[1] == "横浜市西区"
    assert split_address("北海道虻田郡倶知安町1")[1] == "虻田郡倶知安町"
    rec = CardRecord(fields=parse_lines(card_lines()))
    rec.extras["tags"] = "展示会2026、仕入先"
    cd = to_contact(rec)
    assert cd.props["LastName"] == "山田" and cd.props["YomiFirstName"] == "タロウ"
    assert cd.props["Email1Address"] == "taro.yamada@example.co.jp"
    assert cd.categories == "展示会2026, 仕入先"
    export_outlook_csv([rec], tmp_path / "o.csv")
    head = (tmp_path / "o.csv").read_text(encoding="utf-8-sig").splitlines()[0]
    assert '"First Name"' in head and '"E-mail Address"' in head



# ---------------- iPhone 用 QR ----------------
def test_vcard_qr_roundtrip():
    """生成したQRを OpenCV で読み戻し、vCard の中身（日本語含む）が一致することを確認。"""
    import numpy as np
    import cv2
    from meishi.qr import vcard_qr_png
    from meishi.export import vcard_text
    rec = CardRecord(fields=parse_lines(card_lines()))
    png = vcard_qr_png(rec)
    img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    text, _, _ = cv2.QRCodeDetectorAruco().detectAndDecode(img)   # 標準の検出器は日本語(UTF-8)を返さないため
    assert text.replace("\r\n", "\n").strip() == vcard_text(rec, compact=True).replace("\r\n", "\n").strip()
    assert "N:山田;太郎;;;" in text and "X-PHONETIC-FIRST-NAME:タロウ" in text
    assert "ADR;TYPE=WORK:;;丸の内1-2-3" in text and ";千代田区;東京都;100-0005;日本" in text


def test_unread_region_found():
    """OCRが読み飛ばした「部長」を、インクの領域から見つけられること。"""
    import json
    sys.path.insert(0, str(ROOT / "tests"))
    from make_samples import CARDS, draw_card
    from meishi.pipeline import find_unread_regions
    d = json.loads((ROOT / "tests" / "fixtures" / "windows_ocr_dark_bg.json").read_text(encoding="utf-8"))
    lines = [OcrLine.from_dict(x) for x in next(c for c in d["cards"] if c["id"] == 4)["ocr_lines"]]
    regs = find_unread_regions(draw_card(CARDS[2], 0), lines)
    assert len(regs) == 1
    x, y, w, h = regs[0]
    assert 40 <= x <= 70 and 170 <= y <= 200 and h < 50


@pytest.mark.parametrize("src,exp", [
    ("E-mail: ta 「0.yamada@example.co. JP", "E-mail: tar0.yamada@example.co.JP"),
    ("misaki.takahashi@example.0 「 g", "misaki.takahashi@example.0rg"),
    ("WWW. example. 0「g", "WWW.example.0rg"),
])
def test_latinize(src, exp):
    assert tn.latinize_line(src) == exp


# ---------------- フリガナの推定 ----------------
@pytest.mark.parametrize("name,en,email,exp_name,exp_kana,exp_status", [
    # 漢字の読みと英字が一致 → ok（要確認にしない）／食い違い・片方だけ → warning（要確認）
    ("山田 太郎", "Taro Yamada", "", "山田 太郎", "ヤマダ タロウ", "ok"),
    ("渡辺翔", "Sho Watanabe", "", "渡辺 翔", "ワタナベ ショウ", "ok"),            # 区切りも推定
    ("伊藤 健", "Ken Ito", "", "伊藤 健", "イトウ ケン", "warning"),             # 辞書は「タケシ」→英字を優先
    ("伊藤健", "", "ken.ito@example.co.jp", "伊藤 健", "イトウ ケン", "warning"),  # メールから
    ("鈴木 一郎", "", "i.suzuki@example.net", "鈴木 一郎", "スズキ イチロウ", "warning"),
    ("高橋 美咲", "", "", "高橋 美咲", "タカハシ ミサキ", "warning"),             # 漢字だけ→要確認
])
def test_estimate_kana(cfg, name, en, email, exp_name, exp_kana, exp_status):
    from meishi.models import FieldValue, FIELD_KEYS
    f = {k: FieldValue() for k in FIELD_KEYS}
    for k, v in (("name", name), ("name_en", en), ("email", email)):
        if v:
            f[k] = FieldValue(value=v, raw=v, confidence=0.85, status="ok")
    Validator(cfg).run(f)
    assert f["name"].value == exp_name
    assert f["name_kana"].value == exp_kana
    assert f["name_kana"].status == exp_status


def test_romaji_to_katakana():
    from meishi.textnorm import romaji_to_katakana as r2k
    assert [r2k(x) for x in ("Ken", "Satoh", "Hattori", "Namba", "Shunsuke", "Tsutomu")] == \
        ["ケン", "サトウ", "ハットリ", "ナンバ", "シュンスケ", "ツトム"]


# ---------------- メール一致 → 更新 ----------------
def test_email_match_updates_existing(cfg):
    db = Database(cfg.db_path(), cfg.images_dir())
    old = CardRecord(fields=parse_lines(card_lines()))
    old.fields["title"].value = "課長"
    mark_confirmed(old)
    db.insert(old)
    # 昇進後の名刺（メールは大文字混じりでも同一とみなす）
    new = CardRecord(fields=parse_lines(card_lines()))
    new.fields["title"].value = "部長"
    new.fields["email"].value = "Taro.Yamada@example.co.jp"
    new.fields["mobile"].value = ""                      # 空欄は既存値を残す
    db.insert(new)
    assert db.find_email_match(new.get("email"), new.id) == old.id
    changes = db.diff(new, db.get(old.id))
    assert [c[0] for c in changes] == ["title", "email"]
    mark_confirmed(new)
    dst = db.merge_into(new, old.id)
    assert db.count() == 1 and dst.id == old.id
    got = db.get(old.id)
    assert got.get("title") == "部長" and got.get("mobile") == "090-1111-2222"
    assert got.history[-1]["changes"][0] == {"field": "title", "old": "課長", "new": "部長"}
    # 「別人として登録」は保存しても保持される
    other = CardRecord(fields=parse_lines(card_lines()))
    other.separate = True
    db.insert(other)
    assert db.get(other.id).separate is True


# ---------------- 行ごとの読み直し ----------------
@pytest.mark.parametrize("worse,better", [
    ("E-mail: ta 「0.yamada@example.co. JP", "E-mail: taro.yamada@example.co.jp"),
    ("工ノン一ア", "エンジニア"),
    ("ー化学株式会社", "ダミー化学株式会社"),
    ("TEL 03-1234-567S", "TEL 03-1234-5678"),
])
def test_ocr_score(worse, better):
    from meishi.ocrscore import score
    assert score(better) > score(worse)


def test_ocr_score_keeps_name_spacing():
    from meishi.ocrscore import score
    assert score("山田 太郎") == score("山田太朗")   # 同点なら元の読み取りを残す（誤った置換をしない）


def test_refine_lines_with_fake_engine(cfg):
    """全体読みの誤り行だけが、1行読み直しの結果で置き換わること。悪化する読み直しは採用しないこと。"""
    import numpy as np
    from meishi.pipeline import Pipeline
    db = Database(cfg.db_path(), cfg.images_dir())
    p = Pipeline(cfg, db)
    img = np.full((600, 1000, 3), 255, np.uint8)
    lines = [OcrLine("E-mail: ta 「0.yamada@example.co. JP", (50, 100, 600, 30)),
             OcrLine("株式会社サンプル精機", (50, 300, 500, 40))]

    class Fake:
        def recognize(self, im):
            h, w = im.shape[:2]
            # 1行目（幅600→拡大で1000px超）にはきれいな結果、2行目には悪い結果を返す
            txt = "E-mail: taro.yamada@example.co.jp" if w > 1000 else "株式会社サ#プル精機"
            return [OcrLine(txt, (24, 24, w - 48, h - 48))]
    p.primary = Fake()
    out = p.refine_lines(img, lines)
    assert out[0].text == "E-mail: taro.yamada@example.co.jp" and "+line" in out[0].engine
    assert out[1].text == "株式会社サンプル精機"


# ---------------- RapidOCR（入っている環境のみ） ----------------
def test_rapidocr_end_to_end(cfg):
    pytest.importorskip("rapidocr")
    pytest.importorskip("onnxruntime")
    import re
    sys.path.insert(0, str(ROOT / "tests"))
    from make_samples import CARDS
    from test_windows_fixture import _truth
    from meishi.pipeline import Pipeline
    from meishi.imaging import imread
    from meishi.evaluate import norm
    cfg.ocr_engine = "rapidocr"
    p = Pipeline(cfg, Database(cfg.db_path(), cfg.images_dir()))
    recs = p.process_page(imread(SAMPLES / "a4_scan_dark_bg.png"), None, "t.png", 0)
    assert len(recs) == 6
    tot = ok = 0
    for r in recs:
        d = re.sub(r"\D", "", r.get("tel"))
        i, c = next((i, c) for i, c in enumerate(CARDS) if c["tel"].split()[-1].replace("-", "") == d)
        tr = _truth(i, c)
        for k in FIELD_KEYS:
            if tr.get(k) or r.get(k):
                tot += 1
                ok += norm(k, tr.get(k, "")) == norm(k, r.get(k))
    assert ok >= tot - 1, f"{ok}/{tot}"


# ---------------- Phase 1: 1-bit 2値TIFF・角欠け・任意角度 ----------------
@pytest.mark.parametrize("angle", [0, 15, 30, 45, -45, 90, 135])
def test_order_quad_all_angles(angle):
    import math
    import numpy as np
    from meishi.imaging import order_quad, warp_quad
    cx, cy, w, h = 500.0, 500.0, 300.0, 180.0
    rad = math.radians(angle)
    u = np.array([math.cos(rad), math.sin(rad)])
    v = np.array([-math.sin(rad), math.cos(rad)])
    pts = np.array([
        [cx, cy] - u * w / 2 - v * h / 2,
        [cx, cy] + u * w / 2 - v * h / 2,
        [cx, cy] + u * w / 2 + v * h / 2,
        [cx, cy] - u * w / 2 + v * h / 2,
    ], dtype=np.float32)
    q = order_quad(pts[[2, 0, 3, 1]])
    sides = [float(np.linalg.norm(q[(i + 1) % 4] - q[i])) for i in range(4)]
    assert min(sides) > 170.0
    assert abs(sides[0] - sides[2]) < 1e-2 and abs(sides[1] - sides[3]) < 1e-2
    # ±45° でも warp_quad が真っ白にならず内容が残ること
    canvas = np.zeros((1000, 1000, 3), np.uint8)
    import cv2
    cv2.fillConvexPoly(canvas, q.astype(np.int32), (255, 255, 255))
    cv2.circle(canvas, (int(cx), int(cy)), 20, (0, 0, 0), -1)
    warped = warp_quad(canvas, q)
    assert warped.mean() < 250.0 and warped.mean() > 100.0


def test_binary_preprocessing_and_tiff_dpi(tmp_path):
    import numpy as np
    import cv2
    from PIL import Image
    from meishi.imaging import (is_binary_image, is_binary_derived, mask_solid_black_regions,
                                prepare_for_ocr, load_pages_with_meta)
    # 1-bit TIFF（300dpi）の読み取りとメタデータ取得
    card = np.full((650, 1075), 255, np.uint8)
    cv2.putText(card, "TEST CORP", (100, 150), cv2.FONT_HERSHEY_SIMPLEX, 2.0, 0, 4)
    # 右下に大きな黒ベタ三角帯（角デザイン）を配置
    tri = np.array([[820, 649], [1074, 649], [1074, 300]], np.int32)
    cv2.fillConvexPoly(card, tri, 0)
    tif_path = tmp_path / "sample_1bit.tif"
    Image.fromarray(card).convert("1").save(tif_path, compression="group4", dpi=(300, 300))

    pages = load_pages_with_meta(tif_path)
    assert len(pages) == 1
    bgr, meta = pages[0]
    assert meta["is_binary"] is True
    assert meta["dpi"] == pytest.approx((300.0, 300.0), rel=1e-2)
    assert is_binary_image(bgr) and is_binary_derived(bgr)

    # 黒帯だけがマスクされ、文字領域は残ること
    masked = mask_solid_black_regions(bgr)
    assert masked[600, 1020, 0] == 255          # 黒帯内部は白マスクされる
    assert (masked[80:180, 90:500, 0] < 128).sum() > 500  # 文字インクは残る

    # 疑似グレースケール化でアンチエイリアス（中間調）が復元されること
    prep, _ = prepare_for_ocr(bgr, target_width=1800)
    uniq = np.unique(prep[:, :, 0])
    assert len(uniq) > 10


def test_detect_binary_dark_bg_with_border_and_cut_corners():
    import numpy as np
    import cv2
    from meishi.detect import detect_cards
    # 150dpi 相当の黒背景1-bitシート（外周に不均一な白フチ＋角欠け4枚含む7枚・任意角度）
    dpi = 150.0
    mm = dpi / 25.4
    W, H = int(420 * mm), int(297 * mm)
    cw, ch = int(round(91 * mm)), int(round(55 * mm))
    sheet = np.zeros((H, W, 3), np.uint8)
    # 不均一な外周白フチ
    sheet[:60, :] = 255
    sheet[-15:, :] = 255
    sheet[:, :20] = 255
    sheet[:, -55:] = 255

    specs = [
        (560, 500, -3.0, True),
        (1080, 460, 75.0, True),
        (1600, 420, 5.0, False),
        (2200, 380, 90.0, True),
        (550, 1100, -45.0, True),
        (1400, 1180, 78.0, False),
        (2020, 1100, -41.0, False),
    ]
    for cx, cy, ang, cut in specs:
        card = np.full((ch, cw, 3), 255, np.uint8)
        cv2.putText(card, "SAMPLE", (30, 80), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 0, 0), 3)
        if cut:
            # 右下に黒帯（黒背景と同化して角欠けになる）
            tri = np.array([[int(cw * 0.80), ch], [cw, ch], [cw, int(ch * 0.15)]], np.int32)
            cv2.fillConvexPoly(card, tri, (0, 0, 0))
        M = cv2.getRotationMatrix2D((cw / 2, ch / 2), ang, 1.0)
        cos, sin = abs(M[0, 0]), abs(M[0, 1])
        nw, nh = int(ch * sin + cw * cos), int(ch * cos + cw * sin)
        M[0, 2] += nw / 2 - cw / 2
        M[1, 2] += nh / 2 - ch / 2
        rot = cv2.warpAffine(card, M, (nw, nh), flags=cv2.INTER_NEAREST, borderValue=(0, 0, 0))
        mask = cv2.warpAffine(np.full((ch, cw), 255, np.uint8), M, (nw, nh), flags=cv2.INTER_NEAREST)
        x0, y0 = int(cx - nw / 2), int(cy - nh / 2)
        roi = sheet[y0:y0 + nh, x0:x0 + nw]
        roi[mask > 0] = rot[mask > 0]

    quads = detect_cards(sheet, dpi=dpi)
    assert len(quads) == 7
    for q in quads:
        sides = [float(np.linalg.norm(q[(i + 1) % 4] - q[i])) for i in range(4)]
        long_s, short_s = max(sides), min(sides)
        assert cw * 0.94 <= long_s <= cw * 1.08
        assert ch * 0.94 <= short_s <= ch * 1.08


def test_orientation_score_penalizes_vertical_lines():
    from meishi.pipeline import _orientation_score
    horiz = [
        OcrLine("株式会社サンプル精機", (50, 50, 350, 40), 0.98, "rapidocr"),
        OcrLine("E-mail: taro@example.co.jp", (50, 200, 420, 30), 0.98, "rapidocr"),
    ]
    vert = [
        OcrLine("株式会社サンプル精機", (50, 50, 40, 350), 0.98, "rapidocr"),
        OcrLine("E-mail: taro@example.co.jp", (200, 50, 30, 420), 0.98, "rapidocr"),
    ]
    assert _orientation_score(horiz) > _orientation_score(vert) * 3


# ---------------- Phase 2: 同一行結合・マルチパス・辞書ファジー補正・クロスバリデーション ----------------
def test_parse_merge_wide_spaced_name_and_kanji_ichi():
    lines = [
        OcrLine("株式会社サンプル精機", (50, 40, 360, 42), 0.98, "rapidocr"),
        OcrLine("教育部付", (50, 100, 120, 32), 0.99, "rapidocr"),
        # 広い字間で姓と名が分裂＋横棒の「一」が別ボックスになったケース（わずかな縦ずれ含む）
        OcrLine("太", (310, 179, 80, 72), 0.99, "rapidocr"),
        OcrLine("山田", (100, 181, 150, 70), 0.99, "rapidocr"),
        OcrLine("一", (400, 210, 65, 14), 0.92, "rapidocr"),
        # 同じ高さ帯にある小さい英字氏名は結合しないこと
        OcrLine("Taichi Yamada", (560, 200, 180, 22), 0.98, "rapidocr"),
        OcrLine("亍1000005 東京都千代田区丸の内1-2-3", (50, 320, 480, 30), 0.96, "rapidocr"),
    ]
    f = parse_lines(lines)
    assert f["name"].value == "山田 太一"
    assert f["name_en"].value == "Taichi Yamada"
    assert f["department"].value == "教育部付"
    assert f["zip"].value == "100-0005"


def test_validate_email_l_i_and_legal_ocr_fix(cfg):
    lines = [
        L("株式会社サンプル精機".replace("式", "弍"), 40, 40),
        L("石川 太郎", 160, 70),
        L("E-mail: taro_lshikawa@example.co.jp", 320, 26),
    ]
    f = parse_lines(lines)
    Validator(cfg, PostalDict(cfg.postal_db_path()), CorpDict(cfg.corp_db_path())).run(f)
    assert f["company"].value == "株式会社サンプル精機"
    assert f["email"].value == "taro_ishikawa@example.co.jp"


def test_validate_zip_1digit_repair_and_area_code_cross_check(cfg):
    postal = PostalDict(cfg.postal_db_path())
    corp = CorpDict(cfg.corp_db_path())
    # 郵便番号の1桁誤認識（252-0807 → 252-0801）＋市外局番と都道府県の不一致（大阪06 vs 神奈川）
    f = parse_lines([
        L("株式会社モック自動車", 40, 40),
        L("〒252-0807 神奈川県藤沢市長後1-2-3", 280, 28),
        L("TEL 06-6111-2222", 320, 28),
    ])
    Validator(cfg, postal, corp).run(f)
    assert f["zip"].value == "252-0801"
    assert f["zip"].raw == "252-0807"
    assert f["tel"].status == "warning"
    assert any("市外局番" in m for m in f["tel"].messages)

    # 050 IP電話は地域非依存なので警告しない
    f2 = parse_lines([
        L("株式会社モック自動車", 40, 40),
        L("〒252-0801 神奈川県藤沢市長後1-2-3", 280, 28),
        L("TEL 050-1234-5678", 320, 28),
    ])
    Validator(cfg, postal, corp).run(f2)
    assert f2["tel"].status != "warning"


def test_corp_hiragana_variant_and_domain_bonus(tmp_path):
    import csv
    from meishi.dictionaries import build_corp_db, CorpDict
    csv_path = tmp_path / "corp_hira.csv"
    row = [""] * 30
    row[0], row[1] = "1", "9000000000099"
    row[6], row[9], row[10], row[23], row[24], row[28] = (
        "みすゞ工業株式会社", "神奈川県", "藤沢市", "1", "MISUZU INDUSTRIES CO., LTD.", "ミスズコウギョウ"
    )
    with open(csv_path, "w", newline="", encoding="utf-8") as fp:
        csv.writer(fp).writerow(row)
    db_path = tmp_path / "corp.db"
    build_corp_db(db_path, [csv_path])
    c = AppConfig()
    c.data_dir = str(tmp_path)

    f = parse_lines([
        L("みすづ工業株式会社", 40, 40),
        L("神奈川県藤沢市長後1-2-3", 280, 26),
        L("E-mail: taro@misuzu.com", 320, 26),
    ])
    Validator(c, None, CorpDict(db_path)).run(f)
    assert f["company"].value == "みすゞ工業株式会社"
    assert f["company"].status == STATUS_VERIFIED


def test_ocrscore_suspicious_and_orientation():
    from meishi.ocrscore import has_suspicious_chars, card_orientation_score
    assert has_suspicious_chars("電話050=1234-5678") is True
    assert has_suspicious_chars("テストT物流") is True
    assert has_suspicious_chars("電話 050-1234-5678") is False
    good = [OcrLine("株式会社サンプル", (20, 20, 300, 40), 0.99, "rapidocr")]
    bad = [OcrLine("=##|??", (20, 20, 300, 40), 0.40, "rapidocr")]
    assert card_orientation_score(good) > card_orientation_score(bad)


# ---------------- Phase 3: 白背景 1-bit（外周エッジ消失）フォールバック検出 ----------------
def test_detect_white_bg_binary_arbitrary_angles():
    import numpy as np
    import cv2
    from meishi.detect import detect_cards
    dpi = 150.0
    mm = dpi / 25.4
    W, H = int(420 * mm), int(297 * mm)
    cw, ch = int(round(91 * mm)), int(round(55 * mm))
    sheet = np.full((H, W, 3), 255, np.uint8)

    # 外枠を一切描かず、テキスト行＋一部カードに黒ベタ三角帯のみを任意角度で配置
    specs = [
        (520, 480, 18.0, True),
        (1100, 460, 82.0, True),
        (1650, 430, 5.0, False),
        (2200, 430, 87.0, True),
        (540, 1140, 45.0, True),
        (1350, 1200, 78.0, False),
        (1980, 1140, 48.0, False),
    ]
    for cx, cy, ang, has_wedge in specs:
        card = np.full((ch, cw, 3), 255, np.uint8)
        for row_idx, txt in enumerate([
            "ACME CORP", "Quality Tech Dept", "Taro Yamada",
            "100-0005 Tokyo", "TEL 03-1234-5678", "taro@example.jp",
        ]):
            y = 48 + row_idx * 44
            cv2.putText(card, txt, (32, y), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (0, 0, 0), 2)
        if has_wedge:
            tri = np.array([[int(cw * 0.80), ch], [cw, ch], [cw, int(ch * 0.18)]], np.int32)
            cv2.fillConvexPoly(card, tri, (0, 0, 0))
            # 離れた位置の小さな認証バッジ（独立カードとして誤検出されないこと）
            cv2.circle(card, (int(cw * 0.84), int(ch * 0.24)), 22, (0, 0, 0), 2)
            cv2.putText(card, "OK", (int(cw * 0.81), int(ch * 0.26)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 1)
        M = cv2.getRotationMatrix2D((cw / 2, ch / 2), -ang, 1.0)
        cos, sin = abs(M[0, 0]), abs(M[0, 1])
        nw, nh = int(ch * sin + cw * cos), int(ch * cos + cw * sin)
        M[0, 2] += nw / 2 - cw / 2
        M[1, 2] += nh / 2 - ch / 2
        rot = cv2.warpAffine(card, M, (nw, nh), flags=cv2.INTER_NEAREST, borderValue=(255, 255, 255))
        x0, y0 = int(cx - nw / 2), int(cy - nh / 2)
        roi = sheet[y0:y0 + nh, x0:x0 + nw]
        sheet[y0:y0 + nh, x0:x0 + nw] = np.minimum(roi, rot)

    quads_dpi = detect_cards(sheet, dpi=dpi)
    quads_nodpi = detect_cards(sheet, dpi=None)
    assert len(quads_dpi) == 7
    assert len(quads_nodpi) == 7
    for q in quads_dpi:
        sides = [float(np.linalg.norm(q[(i + 1) % 4] - q[i])) for i in range(4)]
        assert cw * 0.90 <= max(sides) <= cw * 1.15
        assert ch * 0.90 <= min(sides) <= ch * 1.15


# ---------------- Phase 4: 1-bit 2値TIFF エンドツーエンド回帰テスト ----------------
@pytest.mark.parametrize("name", ["a3_1bit_dark_bg.tif", "a3_1bit_white_bg.tif"])
def test_detect_1bit_tiff_samples(name):
    import numpy as np
    from meishi.imaging import load_pages_with_meta
    from meishi.detect import detect_cards
    p = SAMPLES / name
    if not p.exists():
        import subprocess
        subprocess.check_call([sys.executable, str(ROOT / "tests" / "make_samples.py")], cwd=ROOT)
    page, meta = load_pages_with_meta(p)[0]
    assert meta["is_binary"] is True
    assert meta["dpi"] == pytest.approx((300.0, 300.0), rel=1e-2)
    quads_dpi = detect_cards(page, dpi=meta["dpi"])
    quads_nodpi = detect_cards(page, dpi=None)
    assert len(quads_dpi) == 6
    assert len(quads_nodpi) == 6
    for q in quads_dpi:
        sides = [float(np.linalg.norm(q[(i + 1) % 4] - q[i])) for i in range(4)]
        assert 1.45 <= max(sides) / max(min(sides), 1.0) <= 1.85


@pytest.mark.parametrize("name", ["a3_1bit_dark_bg.tif", "a3_1bit_white_bg.tif"])
def test_rapidocr_1bit_tiff_end_to_end(cfg, name):
    pytest.importorskip("rapidocr")
    pytest.importorskip("onnxruntime")
    sys.path.insert(0, str(ROOT / "tests"))
    from make_samples import CARDS
    from test_windows_fixture import _truth
    from meishi.pipeline import Pipeline
    from meishi.evaluate import evaluate_scan_page
    p = SAMPLES / name
    if not p.exists():
        import subprocess
        subprocess.check_call([sys.executable, str(ROOT / "tests" / "make_samples.py")], cwd=ROOT)
    cfg.ocr_engine = "rapidocr"
    pipe = Pipeline(cfg, Database(cfg.db_path(), cfg.images_dir()))
    truths = [_truth(i, c) for i, c in enumerate(CARDS)]
    res = evaluate_scan_page(p, truths, pipe)
    assert res.detected_cards == 6, res.report()
    assert res.matched_cards == 6, res.report()
    assert res.upright_cards == 6, res.report()
    assert res.field_correct >= res.field_total * 0.90, res.report()




