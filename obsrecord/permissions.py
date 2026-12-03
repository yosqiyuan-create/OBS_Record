#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
permissions.py — OBS Record: first-run check (F12)

macOS shows its permission dialogs the first time something is used.
This module triggers them on purpose while the user is at the Mac,
so an unattended recording or shutdown never stops at a dialog.

  - shutdown: sends a harmless Apple Event to System Events
    (the same kind of request the shutdown uses) -> macOS asks once.
  - camera / microphone for OBS: OBS asks when it opens the Elgato source.
    Whether it was allowed cannot be read directly, so the check looks at
    what actually arrives: a non-black picture / an audio meter signal.
"""

import subprocess
import time

PRIVACY_PANES = {
    "automation": "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation",
    "camera": "x-apple.systempreferences:com.apple.preference.security?Privacy_Camera",
    "microphone": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
}


def open_privacy(pane: str):
    subprocess.run(["open", PRIVACY_PANES[pane]])


def check_shutdown_permission(timeout=180):
    """Returns (ok: bool, message: str). Shows the macOS dialog the first time."""
    try:
        r = subprocess.run(
            ["osascript", "-e", 'tell application "System Events" to return (exists process "Finder")'],
            capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "許可の確認画面に応答がありませんでした。もう一度お試しください。"
    if r.returncode == 0:
        return True, "電源オフの許可: OK"
    err = (r.stderr or "").strip()
    if "-1743" in err or "not allowed" in err.lower() or "許可" in err:
        return False, ("電源オフの許可がありません。システム設定 →「プライバシーとセキュリティ」→"
                       "「オートメーション」で OBS Record の「System Events」をオンにしてください。")
    return False, f"電源オフの許可を確認できませんでした: {err}"


def check_av(controller, seconds=8.0, log=print):
    """
    Re-creates the Elgato sources (OBS asks for camera/microphone if needed),
    then watches for a non-black picture and an audio signal.
    Returns (video_ok, audio_ok, message).
    """
    controller.setup_sources()
    if controller.sources_ok is False:
        return False, False, "Elgato 4K S が見つかりません（USB 接続を確認してください）。"
    video_ok = audio_ok = False
    deadline = time.time() + seconds
    while time.time() < deadline and not (video_ok and audio_ok):
        try:
            _, _, px = controller.snapshot_gray(64, 36)
            if px and max(px) > 24:
                video_ok = True
        except Exception as e:
            log(f"映像の確認でエラー: {e}")
        db = controller.audio_level()
        if db is not None and db > -90:
            audio_ok = True
        time.sleep(1.0)
    parts = [
        "映像: OK（映像が届いています）" if video_ok else
        "映像: ⚠️ 真っ黒です（OBS のカメラ許可が無いか、Super Box の電源・再生を確認）",
        "音声: OK（音が届いています）" if audio_ok else
        "音声: ⚠️ 音が届いていません（OBS のマイク許可が無いか、無音の画面の可能性）",
    ]
    return video_ok, audio_ok, "\n".join(parts)
