#!/bin/bash
# OBS Record v0.1 — 段階1 接続テスト（5秒録画）
# 結果はデスクトップの OBSRecord_接続テスト結果.txt にも保存されます。

cd "$(dirname "$0")" || exit 1
HERE="$(pwd)"
LOG="$HOME/Desktop/OBSRecord_接続テスト結果.txt"

/opt/homebrew/bin/python3 -u "$HERE/obsrecord/test_connect_record.py" 2>&1 | tee "$LOG"
echo ""
read -p "Enter キーで閉じる..."
