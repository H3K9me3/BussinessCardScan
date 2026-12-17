@echo off
rem ==== exe化（Pythonが入っていないPCに配布する場合） ====
chcp 65001 > nul
cd /d %~dp0
call .venv\Scripts\activate.bat
python -m pip install pyinstaller
pyinstaller --noconfirm --windowed --name MeishiScanner --collect-submodules winrt --collect-data pykakasi --collect-data phonenumbers main.py
echo dist\MeishiScanner\MeishiScanner.exe ができました（data フォルダは exe の隣に作られます）
pause
