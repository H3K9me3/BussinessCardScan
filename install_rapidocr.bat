@echo off
rem ==== 高精度OCR（RapidOCR）を追加する。ネット接続なしで同梱の wheels_ocr から入れる ====
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto NOVENV
".venv\Scripts\python.exe" -m pip install --no-index --find-links wheels_ocr --find-links wheels rapidocr onnxruntime
if errorlevel 1 goto FAIL
echo.
".venv\Scripts\python.exe" scripts\meishi_cli.py diag
echo.
echo 「OK  RapidOCR」と出ていれば完了です。アプリの［ファイル］→［オプション］→［OCR］で主エンジンを RapidOCR にしてください。
pause
exit /b 0
:NOVENV
echo .venv フォルダーがありません。アプリのフォルダーで実行してください。
pause
exit /b 1
:FAIL
echo インストールに失敗しました。画面のエラーをそのまま伝えてください。
pause
exit /b 1
