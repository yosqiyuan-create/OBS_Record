#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_app.py — OBS Record: builds "OBS Record.app" on the Desktop (stage 7)

The .app contains a copy of the obsrecord/ folder and a small launcher that
runs it with Homebrew Python. If Python fails before the app can show its own
error window, the launcher shows a macOS dialog with an "エラーをコピー" button.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import obs_common as oc  # noqa: E402

BUNDLE_ID = "com.urushihara.obsrecord"
SRC_DIR = Path(__file__).resolve().parent
DEST = Path.home() / "Desktop" / "OBS Record.app"
PYTHON = "/opt/homebrew/bin/python3"

INFO_PLIST = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleIdentifier</key>
    <string>{BUNDLE_ID}</string>
    <key>CFBundleName</key>
    <string>OBS Record</string>
    <key>CFBundleDisplayName</key>
    <string>OBS Record</string>
    <key>CFBundleVersion</key>
    <string>{oc.APP_VERSION}</string>
    <key>CFBundleShortVersionString</key>
    <string>{oc.APP_VERSION}</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>CFBundleExecutable</key>
    <string>launcher</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>LSMinimumSystemVersion</key>
    <string>12.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSAppleEventsUsageDescription</key>
    <string>録画終了後に Mac の電源を切るため、System Events を操作します。</string>
</dict>
</plist>
"""

LAUNCHER = f"""#!/bin/bash
# OBS Record v{oc.APP_VERSION} — launcher
export __CFBundleIdentifier={BUNDLE_ID}
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
defaults write {BUNDLE_ID} NSQuitAlwaysKeepsWindows -bool false

DIR="$(cd "$(dirname "$0")" && pwd)"
LOGDIR="$HOME/Library/Application Support/OBS Record/logs"
mkdir -p "$LOGDIR"
ERRLOG="$LOGDIR/launcher_stderr.txt"

{PYTHON} -u "$DIR/../Resources/obsrecord/app.py" 2> "$ERRLOG"
RC=$?

# 3 = the app already showed its own error window
if [ $RC -ne 0 ] && [ $RC -ne 3 ]; then
  SHOWN="OBS Record が起動中に止まりました（終了コード $RC）。"$'\\n\\n'"$(tail -n 12 "$ERRLOG")"
  BTN=$(osascript \\
    -e 'on run argv' \\
    -e 'display dialog (item 1 of argv) with title "OBS Record エラー" buttons {{"閉じる", "エラーをコピー"}} default button 2 with icon stop' \\
    -e 'return button returned of result' \\
    -e 'end run' "$SHOWN" 2>/dev/null)
  if [ "$BTN" = "エラーをコピー" ]; then
    {{ echo "OBS Record v{oc.APP_VERSION} 終了コード $RC"; echo ""; cat "$ERRLOG"; }} | pbcopy
  fi
fi
"""


def make_icon(icns_path: Path):
    from PIL import Image, ImageDraw

    def draw(size):
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        m = size // 10
        d.rounded_rectangle([m, m, size - m, size - m], radius=size // 5, fill=(30, 30, 46, 255))
        cx = cy = size // 2
        r = size // 4
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(220, 53, 53, 255))
        r2 = int(r * 0.42)
        d.ellipse([cx - r2, cy - r2, cx + r2, cy + r2], fill=(255, 235, 235, 255))
        return img

    iconset = Path(tempfile.mkdtemp(suffix=".iconset"))
    try:
        for s in [16, 32, 64, 128, 256, 512]:
            draw(s).save(iconset / f"icon_{s}x{s}.png")
            draw(s * 2).save(iconset / f"icon_{s}x{s}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", "-o", str(icns_path), str(iconset)], check=True)
    finally:
        shutil.rmtree(iconset, ignore_errors=True)


def build(log=print) -> Path:
    if DEST.exists():
        shutil.rmtree(DEST)
    contents = DEST / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    res = contents / "Resources"
    res.mkdir()
    shutil.copytree(SRC_DIR, res / "obsrecord",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "test_*.py"))
    (contents / "Info.plist").write_text(INFO_PLIST, encoding="utf-8")
    launcher = contents / "MacOS" / "launcher"
    launcher.write_text(LAUNCHER, encoding="utf-8")
    os.chmod(launcher, 0o755)
    try:
        make_icon(res / "AppIcon.icns")
    except Exception as e:
        log(f"・アイコンの作成に失敗しました（起動には影響しません）: {e}")
    for cmd in (["xattr", "-dr", "com.apple.quarantine", str(DEST)],   # no "downloaded app" warning
                ["touch", str(DEST)]):                                  # Finder picks up the icon
        try:
            subprocess.run(cmd, capture_output=True)
        except Exception as e:
            log(f"・{cmd[0]} を実行できませんでした（起動には影響しません）: {e}")
    log(f"・アプリを作成しました: {DEST}")
    return DEST


if __name__ == "__main__":
    build()
