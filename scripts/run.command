#!/bin/bash
# 双击运行：扫描本机照片重复 → 打开本地审查页
cd "$(dirname "$0")" || exit 1
PY=$(command -v python3 || true)
if [ -z "$PY" ]; then
  echo "找不到 python3，请先安装 Xcode Command Line Tools：xcode-select --install"
  read -r -p "按回车关闭…"
  exit 1
fi
"$PY" -I photo_dedupe.py scan --data-dir "$HOME/.photo_dedupe" || { read -r -p "扫描失败，按回车关闭…"; exit 1; }
echo ""
echo "正在打开审查页 http://127.0.0.1:8765/ （关闭这个窗口即停止服务）"
"$PY" -I photo_dedupe.py serve --port 8765 --data-dir "$HOME/.photo_dedupe" --open
