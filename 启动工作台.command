#!/bin/bash
# 双击启动「求职工作台」。也可在终端执行：./启动工作台.command --port 8766
cd "$(dirname "$0")" || exit 1
echo "正在启动 求职工作台 …（关闭此终端或按 Ctrl+C 停止）"
exec /usr/bin/env python3 jobkit.py serve --open "$@"
