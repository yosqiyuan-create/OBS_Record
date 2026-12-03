#!/bin/bash
# OBS Record v1.0 — セットアップ（OBS の設定とアプリの作成）
# ダブルクリックで実行。経過とエラーは窓に表示されます。
# 結果はデスクトップの OBSRecord_セットアップ結果.txt にも保存されます。

cd "$(dirname "$0")" || exit 1
HERE="$(pwd)"
PYTHON=/opt/homebrew/bin/python3
LOG="$HOME/Desktop/OBSRecord_セットアップ結果.txt"
echo "OBS Record v1.0 セットアップ — $(date)" > "$LOG"

say() { echo "$1" | tee -a "$LOG"; }

# 窓が出せない段階（Python・tkinter の準備中）のエラーは macOS のダイアログで表示する
fail() {
  say "❌ $1"
  ERRFILE=$(mktemp /tmp/obsrecord_err_XXXXXX)
  { echo "$1"; echo ""; echo "---- 詳細（全文） ----"; cat "$LOG"; } > "$ERRFILE"
  SHOWN="$1"$'\n\n'"---- 直前の出力 ----"$'\n'"$(tail -n 15 "$LOG")"
  BTN=$(osascript \
    -e 'on run argv' \
    -e 'display dialog (item 1 of argv) with title "OBS Record エラー" buttons {"閉じる", "エラーをコピー"} default button 2 with icon stop' \
    -e 'return button returned of result' \
    -e 'end run' "$SHOWN" 2>/dev/null)
  if [ "$BTN" = "エラーをコピー" ]; then
    pbcopy < "$ERRFILE"
    osascript -e 'display dialog "エラーの内容をコピーしました。" with title "OBS Record" buttons {"OK"} default button 1' >/dev/null 2>&1
  fi
  rm -f "$ERRFILE"
  exit 1
}

[ -x "$PYTHON" ] || fail "Python が見つかりません: $PYTHON"
say "・Python: $($PYTHON --version 2>&1)"

if ! "$PYTHON" -c "import tkinter" >>"$LOG" 2>&1; then
  PY_VER=$("$PYTHON" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
  say "・tkinter をインストールします（python-tk@${PY_VER}）"
  /opt/homebrew/bin/brew install "python-tk@${PY_VER}" >>"$LOG" 2>&1 \
    || fail "tkinter のインストールに失敗しました"
fi
say "・tkinter: OK"

say "・obsws-python と Pillow をインストールします"
"$PYTHON" -m pip install --break-system-packages --user --quiet --upgrade obsws-python pillow >>"$LOG" 2>&1 \
  || fail "obsws-python / Pillow のインストールに失敗しました"
"$PYTHON" -c "import obsws_python, PIL" >>"$LOG" 2>&1 || fail "obsws-python / Pillow を読み込めません"
say "・obsws-python / Pillow: OK"

if [ ! -d "/Applications/OBS.app" ]; then
  say "・OBS をインストールします（数分かかります）"
  /opt/homebrew/bin/brew install --cask obs >>"$LOG" 2>&1 || fail "OBS のインストールに失敗しました"
fi
xattr -dr com.apple.quarantine "/Applications/OBS.app" 2>/dev/null || true

# ここから先は窓に経過とエラーを表示
"$PYTHON" -u "$HERE/obsrecord/setup_all.py" 2>&1 | tee -a "$LOG"
