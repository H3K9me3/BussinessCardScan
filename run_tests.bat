@echo off
cd /d %~dp0
call .venv\Scripts\activate.bat
python -m pip install pytest > nul
python tests\make_samples.py
python -m pytest -q tests
pause
