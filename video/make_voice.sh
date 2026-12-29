#!/bin/bash
# 用 macOS 自带中文语音（Tingting）生成每场配音。
# 用法: bash video/make_voice.sh   （在仓库根目录执行）
set -e
cd "$(dirname "$0")/voice"
while IFS='|' read -r id text; do
  [ -z "$id" ] && continue
  say -v Tingting -r 215 -o "s$id.aiff" "$text"
  echo "s$id: $(ffprobe -v error -show_entries format=duration -of csv=p=0 "s$id.aiff")s | $text"
done < lines.txt
