@echo off
rem ==== ネット接続なしで、同梱の wheels フォルダーからライブラリを入れる ====
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto NOVENV
".venv\Scripts\python.exe" -m pip install --no-index --find-links wheels -r requirements.txt
if errorlevel 1 goto FAIL
echo.
echo インストール完了。動作チェックをします。
".venv\Scripts\python.exe" scripts\meishi_cli.py diag
echo.
echo 「OK  Windows標準OCR」と出ていれば準備完了です。run.bat で起動できます。
pause
exit /b 0
:NOVENV
echo .venv フォルダーがありません。先に次のコマンドで作成してください:
echo   python -m venv .venv
pause
exit /b 1
:FAIL
echo インストールに失敗しました。画面のエラーをそのまま伝えてください。
pause
exit /b 1
