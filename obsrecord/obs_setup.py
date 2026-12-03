#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
obs_setup.py — OBS Record setup (stage 0)

Prepares OBS so the user never has to open its window:
  1. quits OBS (config files can only be written while OBS is closed)
  2. backs up the existing OBS settings folder
  3. enables obs-websocket (keeps an existing password if one is set)
  4. suppresses the first-run wizard, the macOS permissions window and auto-updates
  5. writes three quality profiles (4K high / 4K standard / 1080p, HEVC VideoToolbox,
     30 fps, MKV recording with automatic remux to MP4)

Only the keys listed here are changed; other OBS settings are left untouched.
"""

import configparser
import json
import secrets
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import obs_common as oc  # noqa: E402


def log(msg=""):
    print(msg, flush=True)


def packed_version(v: str) -> int:
    parts = [int(p) if p.isdigit() else 0 for p in (v.split(".") + ["0", "0"])[:3]]
    return (parts[0] << 24) | (parts[1] << 16) | parts[2]


def edit_ini(path: Path, changes: dict) -> None:
    """Set only the given keys in an OBS ini file, keeping everything else."""
    cp = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",))
    cp.optionxform = str
    if path.exists():
        text = path.read_text(encoding="utf-8-sig")
        cp.read_string(text)
    for section, kv in changes.items():
        if not cp.has_section(section):
            cp.add_section(section)
        for k, v in kv.items():
            cp.set(section, k, str(v))
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        cp.write(f, space_around_delimiters=False)


def backup_obs_config() -> None:
    if not oc.OBS_CONFIG_DIR.exists():
        log("・OBS の既存設定はありません（バックアップ不要）")
        return
    dest = oc.APP_SUPPORT_DIR / "backup" / time.strftime("obs-studio_%Y%m%d_%H%M%S")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(oc.OBS_CONFIG_DIR, dest,
                    ignore=shutil.ignore_patterns("logs", "crashes", "updates", "*.log"))
    log(f"・OBS の既存設定をバックアップしました:\n    {dest}")


def setup_websocket() -> None:
    settings = oc.load_settings()
    cfg = {}
    if oc.WS_CONFIG_FILE.exists():
        try:
            cfg = json.loads(oc.WS_CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    password = cfg.get("server_password") or settings.get("ws_password") or secrets.token_urlsafe(16)
    port = int(cfg.get("server_port") or 4455)
    if cfg.get("server_password"):
        log("・websocket の既存パスワードをそのまま使います")
    cfg.update({
        "alerts_enabled": False,
        "auth_required": True,
        "first_load": False,
        "server_enabled": True,
        "server_password": password,
        "server_port": port,
    })
    oc.WS_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    oc.WS_CONFIG_FILE.write_text(json.dumps(cfg, indent=4), encoding="utf-8")
    settings.update({"ws_password": password, "ws_port": port})
    oc.save_settings(settings)
    log(f"・obs-websocket を有効にしました（ポート {port}）")


def setup_global_ini(version: str) -> None:
    changes = {
        "General": {
            "FirstRun": "true",                       # no auto-configuration wizard
            "LastVersion": packed_version(version),   # no "what's new" on this version
            "EnableAutoUpdates": "false",
            "MacOSPermissionsDialogLastShown": 100,   # no OBS permissions window
        },
        "BasicWindow": {
            "SysTrayEnabled": "true",                 # needed for --minimize-to-tray
        },
    }
    targets = [oc.OBS_CONFIG_DIR / "global.ini"]
    if (oc.OBS_CONFIG_DIR / "user.ini").exists() or packed_version(version) >= packed_version("31.0.0"):
        targets.append(oc.OBS_CONFIG_DIR / "user.ini")
    for t in targets:
        edit_ini(t, changes)
    log("・初回ウィザード・許可説明画面・自動更新の表示を止めました")


def write_profiles() -> None:
    """One OBS profile per quality x frame rate x format (3 x 2 x 2 = 12)."""
    movies = str(Path.home() / "Movies")
    for q, fps, fmt, profile in oc.all_profiles():
        label, _, out_w, out_h, _ = oc.QUALITY_PRESETS[q]
        kbps = oc.video_kbps(q, fps)
        pdir = oc.PROFILES_DIR / profile
        pdir.mkdir(parents=True, exist_ok=True)
        edit_ini(pdir / "basic.ini", {
            "General": {"Name": profile},
            "Video": {
                "BaseCX": oc.CANVAS_W, "BaseCY": oc.CANVAS_H,
                "OutputCX": out_w, "OutputCY": out_h,
                "FPSType": 0, "FPSCommon": fps,
                "ScaleType": "bicubic",
                "ColorFormat": "NV12", "ColorSpace": "709", "ColorRange": "Partial",
                "AutoRemux": "true" if fmt == "mkv_mp4" else "false",
            },
            "Audio": {"SampleRate": 48000, "ChannelSetup": "Stereo"},
            "Output": {
                "Mode": "Advanced",
                "FilenameFormatting": "%CCYY-%MM-%DD_%hh%mm",
            },
            "AdvOut": {
                "RecType": "Standard",
                "RecFilePath": movies,
                "RecFormat2": "mkv" if fmt == "mkv_mp4" else "mp4",
                "RecEncoder": oc.HEVC_ENCODER_ID,
                "RecAudioEncoder": "ffmpeg_aac",
                "RecTracks": 1,
                "Track1Bitrate": oc.AUDIO_BITRATE_KBPS,
                "RecUseRescale": "false",
                "RecSplitFile": "false",
            },
        })
        (pdir / "recordEncoder.json").write_text(json.dumps({
            "rate_control": "ABR",
            "bitrate": kbps,
            "keyint_sec": 2,
            "profile": "main",
        }, indent=4), encoding="utf-8")
        log(f"・録画設定「{profile}」: {label} / {out_w}×{out_h} / {fps}コマ / "
            f"{oc.FORMATS[fmt]} / {kbps / 1000:g} Mbps / HEVC")


def main(log_fn=None) -> int:
    global log
    if log_fn is not None:
        log = log_fn
    if not oc.OBS_APP.exists():
        raise oc.OBSRecordError("/Applications/OBS.app が見つかりません。")
    version = oc.obs_version()
    log(f"・OBS のバージョン: {version}")
    if packed_version(version) < packed_version("30.0.0"):
        raise oc.OBSRecordError(
            f"OBS {version} は古すぎます（30 以上が必要）。\n"
            "ターミナルで次を実行してから、もう一度セットアップしてください:\n"
            "  brew upgrade --cask obs")

    if oc.obs_is_running():
        log("・設定を書き込むため OBS を終了します")
        oc.quit_obs()

    backup_obs_config()
    setup_websocket()
    setup_global_ini(version)
    write_profiles()

    oc.save_settings(oc.load_settings())     # fills in any new default settings
    log(f"・アプリの設定ファイル: {oc.SETTINGS_FILE}")
    return 0


if __name__ == "__main__":
    from runner_window import run_task
    run_task("OBS Record セットアップ", lambda log_fn: main(log_fn))
