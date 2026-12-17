#!/bin/bash
# ==== Mac（Apple Silicon）用セットアップ: 仮想環境を作り、ライブラリを入れて、テストまで実行 ====
set -e
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
command -v "$PY" >/dev/null || { echo "python3 が見つかりません（brew install python@3.13 など）"; exit 1; }
"$PY" -c 'import sys; assert sys.version_info >= (3, 11), "Python 3.11 以上が必要です"'
[ -d .venv ] || "$PY" -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt pytest
.venv/bin/python tests/make_samples.py >/dev/null
.venv/bin/python -m pytest -q tests
.venv/bin/python scripts/meishi_cli.py diag
echo
echo "セットアップ完了。起動: ./run_mac.command（Finderでダブルクリックでも可）"
