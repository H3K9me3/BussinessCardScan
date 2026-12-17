# 引き継ぎ資料（ChatGPT で改修を続けるためのもの）

> **ChatGPTへの最初のメッセージで、このファイル全体と、改修したいモジュールのファイルを貼り付けてください。**
> 末尾の「6. 依頼テンプレート」もそのまま使えます。

---

## 0. このアプリの目的と前提（変えてはいけない約束）

- A4に並べてスキャンした名刺を、**社用Windows PC内だけで** OCR → 項目化 → DB化 → Excel等に出力する。
- **個人情報を外部に出さない**のが最重要要件。
  - 外部API・クラウドOCR・生成AIへの送信を追加しない。`requests` 等の通信ライブラリを追加しない。
  - Outlook など他のアプリを直接操作しない（Outlook へは CSV を作って人がインポートする方式のみ）。
  - 会社支給 iPhone へは QR コードを画面に表示し、iPhone のカメラで読む方式（同期・送信はしない）。
  - ログに名刺の内容（氏名・メール等）を書かない（件数・エラー種別のみ）。
- OCRの誤認識は必ず起きる前提。**自動補正＋「怪しい所だけ人が見る」確認画面**で正確性を担保する設計。
  補正したら必ず `FieldValue.raw` に元の値を残し、`messages` に理由を書く（ユーザーが検証できるように）。
- Python 3.11+ / PySide6 / SQLite。1ファイル300〜450行程度に保ち、ChatGPTに貼れるサイズを維持する。

## 0.5 開発環境

- 社用Windows PC（本番）: Python 3.14、`.venv`、オフライン導入（wheels / wheels_ocr）。Windows標準OCRも使える。
- Mac（Apple Silicon、開発用）: `./setup_mac.sh` → `./run_mac.command`。Windows OCR は無いので RapidOCR（既定）で動く。
- **実在の名刺データ（data フォルダー）は開発用Macに持ち出さない**。開発・テストは tests/make_samples.py の架空名刺と
  tests/fixtures（実機OCRの出力・架空名刺）で行う。

## 1. フォルダ構成と各モジュールの責務

```
main.py                     起動（ログ設定→MainWindow）
meishi/
  models.py        195行   データモデル（OcrLine / FieldValue / CardRecord）、項目キー、状態定数
  config.py        116行   設定（data/config.json）とデータ保存先のパス
  imaging.py       104行   画像入出力（日本語パス対応）、PDF読込、射影変換、OCR前処理
  detect.py               スキャン（A4/A3/任意サイズ）から名刺の四角形を検出（OpenCV）。
                          名刺1枚の面積を候補の中央値から推定し、つながった塊は収縮で再帰的に切り分ける
  ocr/
    base.py         68行   OCRエンジンの共通IF、日本語トークン連結（字間から姓名の空白を復元）
    rapid_ocr.py           RapidOCR（PP-OCRv6 を ONNX Runtime で実行、モデル同梱・オフライン）★推奨の主エンジン
    windows_ocr.py 137行   Windows.Media.Ocr（pywinrt）。RapidOCR が無い場合の自動フォールバック
    tesseract_ocr.py 71行  Tesseract（任意）
    paddle_ocr.py   60行   PaddleOCR（任意）
    __init__.py            エンジン登録・生成
  parse.py         320行   OCR行 → 項目振り分け（正規表現・キーワード・文字の大きさ）
  textnorm.py      295行   文字の正規化と誤認識の文脈補正（数字/カナ漢字/メール/URL/住所/業務用語）
  dictionaries.py  237行   郵便番号辞書・法人番号辞書の構築（CSV→SQLite）と検索
  validate.py      452行   項目ごとの補正・検証・辞書照合・項目間照合・学習データ照合・信頼度確定
  pipeline.py      203行   1枚の処理（向き判定→OCR→parse→validate→2エンジン突合→保存）
  db.py            209行   SQLite（cards テーブル）、重複検出・統合、学習データ生成
  export.py        140行   Excel / CSV / JSON / vCard 出力、JSON取込
  outlook.py              Outlook取り込み用CSV（Outlook標準の英語列名）。項目の対応表は to_contact() と CSV_COLUMNS
  qr.py                   iPhone登録用QRコード（vCard 3.0 を segno でPNG化。表示のみ・保存/送信しない）
                          vCard本体は export.vcard_text()。ダイアログは ui/qr_dialog.py
  ui/
    main_window.py         Office風の外枠（タイトル帯・リボン配置・左ナビ・ファイル画面・ステータスバー）
    ribbon.py              リボン部品（Ribbon / RibbonPage / RibbonGroup / NavRail）と make_action()
    theme.py               配色とスタイルシート（色はここだけで管理）
    icons.py               内蔵SVGアイコン（外部ファイル不要）
    import_tab.py          取込ビュー（ファイル読込、枠の検出・手修正、OCR実行）
    review_tab.py          確認ビュー（画像＋連絡先カード風フォーム、色分け、候補、重複統合、再OCR）
    list_tab.py            一覧ビュー（Excel風の表・検索・出力）
    settings_dialog.py     オプション画面（左に分類・右に設定。エンジン・しきい値・辞書取込・OCRテスト）
    image_view.py  218行   画像ビュー（ズーム・名刺枠の編集・項目位置のハイライト）
    workers.py      73行   QThread（OCR・辞書構築をバックグラウンド実行）
scripts/meishi_cli.py      コマンドライン（diag / ocr / dump / export / dict-*）
tests/test_core.py         自動テスト27件（OCRエンジン不要）
tests/make_samples.py      架空名刺のA4スキャン画像と辞書サンプルを生成
```

UI と処理は分離してある。**`pipeline.py` 以下はUIなしで動く**（CLI・テストから呼べる）。

### 画面の構成（Office風UI）

```
タイトル帯 : クイックアクセス(保存・確認済・Excel) | アプリ名 | 検索ボックス(Ctrl+F) | ヘルプ
リボン     : ［ファイル］ホーム／取込／確認／一覧・出力／表示   （Ctrl+F1 で折りたたみ）
左ナビ     : 取込 (Ctrl+1) ／ 確認 (Ctrl+2・未確認件数) ／ 一覧 (Ctrl+3)
本体       : QStackedWidget で3つのビューを切替。リボンの［取込］［確認］［一覧・出力］タブとも連動
ステータス : 件数 | メッセージ | 進捗バー | OCRエンジン | ズームスライダー（表示中の画像と連動）
［ファイル］: バックステージ（情報・取り込む・エクスポート・オプション・使い方・終了）
```

**操作（ボタン）の仕組み**: 各ビューが `self.actions`（`ribbon.make_action` で作る QAction の辞書）を持ち、
`main_window._build_ribbon()` がそれをリボンに並べる。同じ QAction をホームタブ・各タブ・右クリック
メニュー・クイックアクセスで共有するので、有効/無効は `update_actions()` を1か所直せば全部に反映される。

**ボタンを1つ足す手順**:
1. 該当ビューの `_build_actions()` に `make_action(self, "名前", "アイコン名", 処理, "ショートカット", "説明", "大ボタン表示\n2行目")` を追加
2. アイコンが無ければ `icons.py` の `ICONS` に SVG を追加（24×24、線色 `{c}`、強調色 `{a}`）
3. `main_window._build_ribbon()` で `g.add_large(...)` か `g.add_smalls([...])` に入れる
4. 必要なら `update_actions()` に有効/無効の条件を追加

## 2. データの流れと状態

```
detect_cards(page) → quads → warp_quad + trim_border → card画像
Pipeline.process_card(card):
  orient_and_ocr: 0/180/90/270度でOCRし _orientation_score が最大の向きを採用
  parse_lines(lines) → dict[項目キー, FieldValue]
  Validator.run(fields) → 補正済み fields と extras（法人番号）
  （副エンジン設定時）同じ処理をしてmerge_engine_results
  画像を data/images/YYYYMM/<uuid>.png に保存 → find_duplicates → db.insert（review_status=pending）
確認画面で修正 → mark_confirmed（全項目 status=manual）→ db.update → pipeline.refresh_learned()
```

`FieldValue.status`（UIの色・要確認判定に直結）:

| status | 意味 | 色 | 要確認 |
|---|---|---|---|
| verified | 辞書・項目間照合・学習データ・2エンジン一致で裏付け | 緑 | いいえ |
| ok | 書式OKだが裏付けなし | 白 | 信頼度<しきい値(0.8)なら はい |
| corrected | 文字種ルールで自動補正 | 青 | はい |
| warning | 照合不一致・推定値・候補あり | 黄 | はい |
| error | 書式不正 | 赤 | はい |
| manual | 人が確認・修正済み | 白 | いいえ |

`_set()`（validate.py）は「warning/error を ok/corrected で上書きしない」。新しい検証を足すときもこれを使う。

DB: `cards` テーブルに項目ごとの列＋`meta_json`（各項目の raw/confidence/status/messages/candidates/bbox と OCR行）。
列を増やすときは `models.FIELD_KEYS` または `EXTRA_KEYS` に足せば、`db._init()` が既存DBに `ALTER TABLE` で列を追加する。

## 3. よくある改修のやり方

**A. 補正ルールを足す**（例: 「㈲」の扱い、新しい誤認識パターン）
1. `textnorm.py` の該当テーブル（`DIGIT_CONFUSIONS` / `KANA_KANJI_PAIRS` / `TLD_FIXES` / `BUILTIN_TERMS`）に追加
2. `tests/test_core.py` の parametrize にケースを追加 → `run_tests.bat`

**B. 項目の振り分けを直す**（例: 役職が氏名扱いになる）
1. 実物の名刺で `python scripts\meishi_cli.py dump card.png` を実行し、OCR行と結果を確認
2. **出力された「OCR行」をChatGPTに貼る**（氏名・メール等は架空の値に置き換えてから貼ること）
3. `parse.py` の `TITLES` / `DEPT_RE` / 分類順序を修正し、`test_core.py` に同じ並びの行データでテストを追加

**C. OCRエンジンを足す**: `ocr/base.py` の docstring 手順どおり。`recognize()` は入力画像座標の `OcrLine` を返す。

**D. 項目を足す**（例: 「部署(英字)」）: `models.FIELD_KEYS/FIELD_LABELS` → `parse.py` で値を入れる →
必要なら `validate.py` → `export.py` の列幅 → UIは自動で増える。

**E. 出力形式を足す**: `export.py` に関数を足し、`list_tab.py` のボタン定義のタプルに追加。

## 4. テスト

### 精度の測り方（改修の前後で必ず比較する）
- `meishi/evaluate.py`: 正解付きOCR行に parse→validate をかけ、正解率と「見逃し」（誤りなのに要確認にならない）を集計。
- `python scripts\meishi_cli.py evaluate [JSON]`: 確認済みの名刺（人が直した値＝正解）で評価。画面では［表示］→［精度レポート］。
- `tests/fixtures/windows_ocr_dark_bg.json`: **Windows OCR 実機の出力**（架空名刺6枚）。`tests/test_windows_fixture.py` で回帰テスト。
  実機出力の癖（このデータで判明し対策済み）:
  - 日本語の間に空白が入る（「テス ト物流」「〒 810 ー 0001」）、数字の区切りが「ー」になる
  - 英字の化け: r→「、o→0、I→l（「ta 「0.yamada」「0「g」「lto」）、ドメインの途中に空白（「example. CO. JP」）
  - 濁点の読み落とし（ダ→タ、ビ→ヒ）、カタカナ「ニ」と漢字「二」の取り違え
  - 短い語（「部長」）や行頭の文字（「ダミ」ー化学）を丸ごと読み飛ばす
    → pipeline.find_unread_regions() でインクがあるのに未読の領域を探し、拡大して再OCR

- `run_tests.bat`（= `python tests\make_samples.py` → `python -m pytest -q tests`）。全件PASSを維持する。
- OCRエンジンに依存しないテスト設計（`OcrLine` を手で作って parse/validate を検証）。
- 実名刺を使った確認は社内PCで行い、**テストデータやChatGPTへの貼付には実在の個人情報を使わない**。

## 5. 既知の制約・未実装（優先度順のTODO）

1. **Windows OCR の実機検証が未完了**。開発環境（Linux）では Tesseract で全工程を検証済み。
   Windows側は pywinrt の型定義でAPI名・引数を照合済みだが未実行。最初に
   `python -m meishi.ocr.windows_ocr tests\samples\single_card_1.png` で動作確認すること。
   失敗時の確認点: (a) pywinrt パッケージ一式の導入、(b) 日本語OCR言語機能、(c) スレッド初期化
   （`_ensure_mta`）。OCRはすべてワーカースレッド（`ui/workers.py`）から呼ぶ設計にしてある
   （QtのメインスレッドはSTAで初期化されるため）。新たにOCRを呼ぶ処理を足すときもこの方針を守る。
2. **縦書き名刺**: Windows OCR は縦書きの日本語が苦手。対策案: 縦書き判定（行の bbox が縦長）→
   名刺を90°回転して文字列を読み、文字順を並べ替える／Tesseract `jpn_vert` を副エンジンに使う。
3. **裏面（英語面）**: 現状は別の名刺として登録される。表裏をペアにして英字項目（name_en 等）を統合する機能。
4. **ロゴの社名**（画像化された社名）は読めないことがある → メールドメイン学習で補完している。
   既知ドメイン→会社名の対応表を手で登録できるUIがあると良い。
5. 同名法人が複数ある場合の法人番号選択UI（現状は所在地一致で自動選択、決まらなければ空欄＋警告）。
6. 大量データ時の一覧表示（1万件超）は `QTableWidget` → `QTableView`＋モデルへの置換を検討。
7. 社内ルールに合わせた Excel テンプレート出力（列順・書式の設定ファイル化）。
8. Outlook連携は「CSVを作ってOutlook側でインポート」方式に限定する（ユーザーの方針）。
   COM（pywin32）や Graph API による Outlook の直接操作は追加しないこと。
   クラシック版で列が自動対応しない場合に備え、日本語列名版のCSVを選べるようにするのは改善候補。

## 6. 依頼テンプレート（ChatGPTに貼る文面）

```
あなたはPython/PySide6のエンジニアです。添付の引き継ぎ資料のアプリ「名刺スキャナ」を改修します。
守ること:
- 外部通信・クラウドAPIを追加しない。ログに名刺の内容を出さない。
- 補正したら FieldValue.raw に元の値、messages に理由を残す。状態は validate._set() で設定する。
- 既存のテスト（tests/test_core.py）が通ること。新しい挙動にはテストを追加すること。
- 変更は「ファイル名」と「差し替える関数全体」の単位で提示すること（部分的な断片ではなく）。

改修内容: （ここに書く）
関連ファイル: （該当モジュールを貼る）
再現データ: （dump の OCR行。個人情報は架空の値に置き換え済み）
```

## 6.1 OCRエンジンの選定（v1.9）

- 候補を Python 3.14 / Windows / オフラインの条件で比較した結果、RapidOCR を推奨に採用。
  PaddleOCR 本体（paddlepaddle）は 3.14 用の配布が無い。EasyOCR は torch（数百MB）が必要で、モデルの事前取得も要る。
- RapidOCR の日本語専用モデル（PP-OCRv4 japan）は modelscope.cn からの取得が必要なため不採用。
  同梱の PP-OCRv6 small（中国語・日本語・英語の多言語）で架空名刺12枚・全138項目が正解した。
- 信頼度≥0.9 の行は refine_lines（1行読み直し）を省略して速度を確保。
- 追加ライブラリ: rapidocr, onnxruntime と依存（omegaconf, shapely, pyclipper, protobuf, flatbuffers, requests 等）。
  requests はモデルのダウンロード用だが、同梱モデルを使うので通信は発生しない。

## 6.2 検出・OCRの補強（v1.8）

- detect.detect_at(): クリック点の周辺だけ再検出 → 塗りつぶし → 標準サイズ枠、の順で枠を作る。
- pipeline.refine_lines(): 行ごとに切り出し（文字高さ≈56pxに拡大、グレー／二値化の2通り）で再OCRし、
  ocrscore.score() が元より 0.9 以上高いときだけ置換。氏名の空白は減点しない（誤置換防止）。
  ※ Windows OCR 実機での効果は未検証（Tesseractを代わりに使った模擬テストで、実機の誤読行が正しく置き換わることを確認）。
- diagnostics.export_diagnostic(): 文字（ページ長辺5%未満の小さな形）を周囲の色で塗りつぶし＋ぼかし。
  OCRで確認して日本語・メールがほぼ読めないこと（A4で186字→6字の断片、メール5→0）。
- backing_sheet.make_backing_pdf(): 濃いグレー85%の裏当て台紙PDF（Pillowで生成）。

## 6.3 メール一致時の更新（ユーザー要望で確定した仕様）

- 取込時: db.find_duplicates() がメール一致（大文字小文字無視）を最優先で見つけ、duplicate_of に入れる。
- 確認画面: review_tab.update_target() がメール一致を判定し、青い帯で変更点（db.diff）を表示。
- ［確認済にして次へ］: メール一致なら db.merge_into() で既存を更新し、新しい行は削除（新規登録しない）。
  空欄は既存値を残す／交換日・画像は新しいものに／変更点は CardRecord.history に記録（meta_json の history）。
- ［別人として新規登録］: CardRecord.separate=True を保存し、以後は更新対象にしない。
- 氏名＋会社名だけ一致は自動更新しない（同姓同名の別人があり得るため）。手動の［既存に統合］のみ。
- OCRのままの値で既存を上書きしないよう、更新は必ず確認画面を経由する（取込時の自動上書きはしない）。

## 6.4 フリガナ推定（validate._estimate_kana）

- 漢字の読み: pykakasi（辞書）。人名は特殊な読みが多い（健→タケシ／ケン）ので単独では要確認。
- ローマ字: 英字氏名 → 無ければメールのユーザー名。textnorm.romaji_to_katakana() でカタカナ化（伸ばす音は判別不可）。
- 一致判定は「伸ばす音を無視したローマ字」（ou/uu/oh→o,u）。一致した部分は辞書の読みを使う（伸ばす音も正しく入る）。
- 推定したカナは英字氏名から作った部分を含むため、_cross_names での英字氏名との照合（裏付け）から除外する（循環防止）。

## 6.5 切り出し（detect.py）の検証結果

合成画像（tests/make_samples.py と同じ描画）での検出数。名刺の傾き ±1°。

| 隙間 | 黒背景 | 薄いグレー背景 | 白背景（白い原稿台） |
|---|---|---|---|
| 5mm以上 | 全数 | 全数 | 8〜9割 |
| 3mm | 全数 | 約9割 | 約8割 |
| 2mm | 約6割 | 約8割 | ほぼ不可 |

白背景に白い名刺でも、輪郭ベースで 0 件となった場合は `detect_white.py` の文字塊クラスタリングによるフォールバック検出が自動で動作する。
運用上は引き続き「黒い紙をかぶせる・5mm以上離す」が最も高精度で、取りこぼしは取込画面の［枠を追加］で補える。改善する場合は `tests/test_core.py` の `test_detect` / `test_detect_1bit_tiff_samples` に条件を足してから行うこと。

## 6.6 1-bit モノクロ2値TIFF・任意角度対応（v1.9.1+）

- `imaging.py`: `load_pages_with_meta()` で CCITT Group 4 等の 1-bit マルチページ TIFF と DPI タグを取得。
  `order_quad()` を重心偏角ソートに改め ±45° 回転での頂点重複（白紙破綻）を解消。
  1-bit 入力では `warp_quad()` の 2倍スーパーサンプリング（SSAA）と `prepare_for_ocr()` の黒帯マスク＋CLAHEスキップ＋疑似グレースケール化を適用。
- `detect.py` / `detect_white.py`:
  - 黒背景 1-bit: `_strip_border_frame()` で不均一な外周白フチを連結成分ベースで除去し、角欠け（濃色デザインの背景同化）を支配的直交2軸＋DPI/健全カード中央値寸法（91×55mm）で外挿復元。
  - 白背景 1-bit: 輪郭検出が 0 件のとき `detect_white.detect_cards_white_bg()` が黒ベタ帯・影線を除いた文字塊クラスタリング＋近傍文字重心＆投影鋭度による角度推定＋認証バッジ吸収で回転矩形を生成。
- `pipeline.py` / `ocrscore.py` / `rapid_ocr.py`:
  - 向き判定時は `RapidOcrEngine.recognize(use_cls=False)` と `ocrscore.card_orientation_score()`（横書きbbox比率評価）により 0°/90°/180°/270° を正確に識別。
  - `refine_lines()` は2値由来画像の重複二値化をスキップし、記号化け・低信頼行に対して標準版／軽度太字版のマルチパス再OCRを実施（隣接行巻き込み防止ガード付き）。`_recover_trailing_kanji()` で氏名末尾の細い「一」等の欠落を認識単独パスで補完。
- `parse.py` / `textnorm.py` / `dictionaries.py` / `validate.py`:
  - `_merge_same_row_lines()` で広い字間により分裂した同一行の漢字氏名ボックスを結合、`is_noise()` の漢字「一」誤除去を修正。
  - `PostalDict.zips_for_address()` の都道府県別ファジーフォールバック、住所からの1桁郵便番号自動修復、固定電話市外局番⇔都道府県クロスバリデーション、`CorpDict` のひらがな濁点・`ゞ/づ/ず` 展開＋メール/URLドメイン照合、メールユーザー名の `l/i` 等英字誤認識補正を追加。
- 回帰テスト: `tests/make_samples.py` に架空名刺による 1-bit A3 TIFF（黒背景・白背景）生成を追加し、`evaluate.evaluate_scan_page()` と `tests/test_core.py` でエンドツーエンド検証を自動化。

## 7. 辞書ファイルの仕様メモ

- 郵便番号 `KEN_ALL.CSV`（Shift_JIS）/`utf_ken_all.csv`（UTF-8）: 列2=郵便番号7桁, 6=都道府県, 7=市区町村, 8=町域。
  町域の「（…）」以降は除去、「以下に掲載がない場合」は空にして格納。
- 事業所 `JIGYOSYO.CSV`: 列2=事業所名, 3=都道府県, 4=市区町村, 5=町域, 6=番地, 7=郵便番号。
  会社名との照合にも使う（`validate._zip_address`）。
- 法人番号（国税庁 基本3情報 CSV・Unicode、ヘッダーなし）: 列1=法人番号, 6=商号, 9=都道府県, 10=市区町村,
  18=閉鎖年月日, 23=最新履歴, 24=英語表記, 28=フリガナ（リソース定義書の項番−7 が列番号）。
  仕様変更時は `dictionaries.py` の `CORP_COL_*` 定数だけ直せばよい。
- 法人辞書は SQLite FTS5（trigram）で候補を絞り rapidfuzz で順位付け。古い SQLite では LIKE にフォールバック。
