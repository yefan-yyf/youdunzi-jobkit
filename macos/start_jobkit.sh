#!/bin/bash
# 油墩子求职工作台 · macOS 桌面入口的启动逻辑
#
# 用法：
#   ./macos/start_jobkit.sh
#   JOBKIT_PORT=8899 JOBKIT_NO_OPEN=1 ./macos/start_jobkit.sh   # 隔离测试
#
# 行为：已运行则直接打开页面；未运行则后台启动、等健康检查通过后打开。
# 只绑定 127.0.0.1；不改 data/profile，不触发 AI，不自动投递。

set -u

ROOT="${JOBKIT_ROOT:-$(cd "$(dirname "$0")/.." && pwd -P)}"
PORT="${JOBKIT_PORT:-8765}"
URL="http://127.0.0.1:${PORT}"
PYTHON="${JOBKIT_PYTHON:-/usr/bin/python3}"
LOG_DIR="${JOBKIT_LOG_DIR:-$HOME/Library/Logs/YoudunziJobkit}"
if ! mkdir -p "$LOG_DIR" 2>/dev/null; then
  LOG_DIR="${TMPDIR:-/tmp}/youdunzi-jobkit-logs"
  mkdir -p "$LOG_DIR" 2>/dev/null || true
fi
LOG="$LOG_DIR/server-${PORT}.log"
PIDFILE="$LOG_DIR/server-${PORT}.pid"
ERROR_FILE="$LOG_DIR/launch-error.txt"
rm -f "$ERROR_FILE" 2>/dev/null || true

fail() {
  printf '%s\n' "$1" >&2
  printf '%s\n' "$1" > "$ERROR_FILE" 2>/dev/null || true
  exit "${2:-1}"
}

# Finder 启动 .app 时环境很干净，不能依赖交互式 shell 的 PATH。
# 玄学 / 历法引擎需要 Node；这里显式探测本机已有的可信 Node。
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
find_node() {
  if [ -n "${JOBKIT_NODE:-}" ] && [ -x "$JOBKIT_NODE" ]; then
    printf '%s\n' "$JOBKIT_NODE"
    return 0
  fi
  local c
  for c in \
    "$(command -v node 2>/dev/null || true)" \
    "$HOME/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/node/bin/node" \
    "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/primary-runtime/dependencies/node/bin/node" \
    "/opt/homebrew/bin/node" \
    "/usr/local/bin/node"; do
    if [ -n "$c" ] && [ -x "$c" ]; then
      printf '%s\n' "$c"
      return 0
    fi
  done
  return 1
}
NODE_BIN="$(find_node 2>/dev/null || true)"
if [ -n "$NODE_BIN" ]; then
  export PATH="$(dirname "$NODE_BIN"):$PATH"
  export JOBKIT_NODE="$NODE_BIN"
fi

# 用工作台自己的 /api/config 判断，避免把同端口其它程序当成本地工作台。
health() {
  /usr/bin/curl -fsS --connect-timeout 0.5 --max-time 1 "${URL}/api/config" 2>/dev/null \
    | /usr/bin/grep -q '"statuses"'
}

if health; then
  if [ "${JOBKIT_NO_OPEN:-0}" != "1" ]; then
    /usr/bin/open "$URL"
  fi
  printf '工作台已在运行：%s\n' "$URL"
  exit 0
fi

if /usr/sbin/lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  fail "端口 $PORT 已被其它程序占用。请先关闭占用它的程序，或设置 JOBKIT_PORT 换一个端口。"
fi

if [ ! -x "$PYTHON" ]; then
  fail "找不到 Python：$PYTHON"
fi
if [ ! -f "$ROOT/jobkit.py" ]; then
  fail "找不到项目文件：$ROOT/jobkit.py"
fi

printf '\n[%s] 启动油墩子求职工作台（端口 %s）\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$PORT" >> "$LOG"
(
  cd "$ROOT" || exit 1
  exec /usr/bin/nohup /usr/bin/env PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    "$PYTHON" -B jobkit.py serve --port "$PORT" >> "$LOG" 2>&1 < /dev/null
) &
PID=$!
printf '%s\n' "$PID" > "$PIDFILE"

i=0
while [ "$i" -lt 120 ]; do
  if health; then
    if [ "${JOBKIT_NO_OPEN:-0}" != "1" ]; then
      /usr/bin/open "$URL"
    fi
    printf '已启动：%s\n日志：%s\n' "$URL" "$LOG"
    exit 0
  fi
  if ! kill -0 "$PID" 2>/dev/null; then
    break
  fi
  sleep 0.25
  i=$((i + 1))
done

kill "$PID" 2>/dev/null || true
DETAIL="启动失败，服务没有在 30 秒内就绪。"
if [ -f "$LOG" ]; then
  DETAIL="${DETAIL}

$(tail -n 12 "$LOG" | tr -d '\r')"
fi
fail "$DETAIL"
