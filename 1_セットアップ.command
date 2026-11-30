#!/bin/bash
# OBS Record v0.1 — 段階0 セットアップ
# ダブルクリックで実行。結果はデスクトップの OBSRecord_セットアップ結果.txt にも保存されます。

cd "$(dirname "$0")" || exit 1
HERE="$(pwd)"
PYTHON=/opt/homebrew/bin/python3
LOG="$HOME/Desktop/OBSRecord_セットアップ結果.txt"
: > "$LOG"

run() {
  echo "OBS Record v0.1 セットアップ — $(date)"
  echo ""

  if [ ! -x "$PYTHON" ]; then
    echo "❌ Python が見つかりません: $PYTHON"; return 1
  fi
  echo "・Python: $($PYTHON --version 2>&1)"

  if ! "$PYTHON" -c "import tkinter" 2>/dev/null; then
    PY_VER=$("$PYTHON" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
    echo "・tkinter をインストールします（python-tk@${PY_VER}）"
    /opt/homebrew/bin/brew install "python-tk@${PY_VER}" || { echo "❌ tkinter のインストールに失敗しました"; return 1; }
  fi
  echo "・tkinter: OK"

  echo "・obsws-python をインストールします"
  "$PYTHON" -m pip install --break-system-packages --user --quiet --upgrade obsws-python \
    || { echo "❌ obsws-python のインストールに失敗しました"; return 1; }
  "$PYTHON" -c "import obsws_python" || { echo "❌ obsws-python を読み込めません"; return 1; }
  echo "・obsws-python: OK"

  if [ ! -d "/Applications/OBS.app" ]; then
    echo "・OBS をインストールします（数分かかります）"
    /opt/homebrew/bin/brew install --cask obs || { echo "❌ OBS のインストールに失敗しました"; return 1; }
  fi
  xattr -dr com.apple.quarantine "/Applications/OBS.app" 2>/dev/null || true

  echo ""
  "$PYTHON" "$HERE/obsrecord/obs_setup.py" || { echo "❌ OBS の設定に失敗しました"; return 1; }

  echo ""
  echo "✅ セットアップ完了。次は「2_接続テスト.command」をダブルクリックしてください。"
}

run 2>&1 | tee -a "$LOG"
echo ""
read -p "Enter キーで閉じる..."
