#!/usr/bin/env bash
# 公众号研究台 · 启动脚本（macOS / Linux）
# 跨平台启动器见 run.py；Windows 请双击 start.bat。
set -euo pipefail
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "[错误] 没有找到 python3。请先安装 Python 3.10+：https://www.python.org/downloads/"
  exit 1
fi
exec "$PYTHON_BIN" run.py "$@"
