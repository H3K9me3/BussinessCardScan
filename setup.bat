@echo off
rem ==== 初回セットアップ: 仮想環境を作り、必要なライブラリを入れる ====
chcp 65001 > nul
cd /d %~dp0
where py > nul 2>&1 || (echo Python が見つかりません。Python 3.11 以上をインストールしてください。& pause & exit /b 1)
if not exist .venv py -3 -m venv .venv
call .venv\Scripts\activate.bat
if exist wheels (
  echo オフライン用 wheels フォルダからインストールします
  python -m pip install --no-index --find-links wheels -r requirements.txt
) else (
  python -m pip install --upgrade pip
  python -m pip install -r requirements.txt
)
if errorlevel 1 (echo インストールに失敗しました。社内プロキシの設定を確認してください。& pause & exit /b 1)
python scripts\meishi_cli.py diag
echo.
echo セットアップ完了。run.bat で起動します。
pause
