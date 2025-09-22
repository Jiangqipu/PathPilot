#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_BIN="$REPO_ROOT/venv/bin/python"

if [[ ! -x "$VENV_BIN" ]]; then
  echo "未找到虚拟环境，请先执行: python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt" >&2
  exit 1
fi

REQUEST_PAYLOAD=$(cat <<'PAYLOAD'
2
郑州明天的天气如何
驻马店呢？
new
帮我规划周五从河南日报报业大厦到曲阜三孔景区附近的有游泳池的酒店的行程
退出
PAYLOAD
)

LOG_DIR="$REPO_ROOT/tests/logs"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
LOG_FILE="$LOG_DIR/acceptance_${RUN_TS}.log"

cd "$REPO_ROOT"
export PYTHONUNBUFFERED=1

# `printf '%s\n'` 保证输入流以换行结束，避免 main.py 继续等待交互
printf '%s\n' "$REQUEST_PAYLOAD" | "$VENV_BIN" -u src/main.py | tee "$LOG_FILE"
TEST_STATUS=${PIPESTATUS[1]}

if [[ $TEST_STATUS -eq 0 ]]; then
  echo "[INFO] 测试完成，结果已写入 $LOG_FILE"
else
  echo "[ERROR] 测试失败，请查看 $LOG_FILE" >&2
fi

exit $TEST_STATUS
