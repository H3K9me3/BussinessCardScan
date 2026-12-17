@echo off
rem ==== ネットにつながるPCで実行: オフラインPC用のインストール一式を wheels\ に集める ====
chcp 65001 > nul
cd /d %~dp0
py -3 -m pip download -r requirements.txt -d wheels --only-binary=:all:
echo wheels フォルダごと社内PCにコピーし、setup.bat を実行してください。
pause
