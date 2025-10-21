#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")"/.. && pwd)"

# 确保旧进程终止，避免端口占用
pkill -f "src.web_ui" 2>/dev/null || true

source "$ROOT_DIR/../venv/bin/activate"

cd "$ROOT_DIR"

python -m src.web_ui
