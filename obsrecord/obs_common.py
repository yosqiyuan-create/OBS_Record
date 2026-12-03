#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
obs_common.py — OBS Record shared module

Everything needed to drive OBS without the user touching OBS:
  - paths and settings file
  - quality / frame-rate / format presets and their OBS profile names
  - launching / quitting OBS (hidden in the menu bar)
  - connecting via obs-websocket
  - creating the scene collection / scene / Elgato sources
  - applying recording settings (profile), save folder and file name
  - disk-space arithmetic
"""

import json
import logging
import os
import plistlib
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

APP_NAME = "OBS Record"
APP_VERSION = "1.1.0"
APP_AUTHOR = "Urushihara"

HOME = Path.home()
OBS_APP = Path("/Applications/OBS.app")
OBS_CONFIG_DIR = HOME / "Library" / "Application Support" / "obs-studio"
WS_CONFIG_FILE = OBS_CONFIG_DIR / "plugin_config" / "obs-websocket" / "config.json"
PROFILES_DIR = OBS_CONFIG_DIR / "basic" / "profiles"

APP_SUPPORT_DIR = HOME / "Library" / "Application Support" / "OBS Record"
SETTINGS_FILE = APP_SUPPORT_DIR / "settings.json"
LOG_DIR = APP_SUPPORT_DIR / "logs"

SCENE_COLLECTION = "OBS Record"
SCENE_NAME = "OBS Record"
VIDEO_INPUT_NAME = "Elgato 映像"
AUDIO_INPUT_NAME = "Elgato 音声"
DEVICE_KEYWORD = "elgato"          # matched case-insensitively against device names

CANVAS_W, CANVAS_H = 3840, 2160
HEVC_ENCODER_ID = "com.apple.videotoolbox.videoencoder.ave.hevc"
AUDIO_BITRATE_KBPS = 192

# key -> (label, profile base name, output width, output height, video kbps at 30 fps)
QUALITY_PRESETS = {
    "4k_high": ("4K 高画質", "OBSRecord_4K_High", 3840, 2160, 40000),
    "4k_std":  ("4K 標準",   "OBSRecord_4K_Std",  3840, 2160, 25000),
    "1080p":   ("1080p",     "OBSRecord_1080p",   1920, 1080, 12000),
}
QUALITY_ORDER = ["4k_high", "4k_std", "1080p"]          # high -> low
FPS_CHOICES = [30, 60]
FPS60_KBPS = {"4k_high": 60000, "4k_std": 38000, "1080p": 18000}   # plan v1.5, ch.3

FORMATS = {
    "mkv_mp4": "MKV→MP4",     # record MKV, OBS remuxes to MP4 after stopping
    "mp4": "MP4",             # record MP4 directly
}

DEFAULTS = {
    "quality": "4k_std",
    "fps": 30,
    "format": "mkv_mp4",
    "save_folder": "",
    "title": "",                  # 録画名 (cleared after each recording)
    "confirm_empty_name": True,   # ask before recording with an empty 録画名
    "stop_after_enabled": False,
    "stop_after_minutes": 180,
    "shutdown_after": False,
    "detect_wait_limit_minutes": 60,
    "schedule": None,             # {"start": iso, "end": iso, "folder":..., "title":...}
    "perm_av_ok": None,           # True / False / None(unknown)
    "perm_shutdown_ok": None,
    "detector": {                 # tuning for the experimental movie-start detector
        "interval_sec": 2.0,
        "dark_level": 18,         # mean brightness (0-255) at/below which a frame counts as "black"
        "motion_level": 3.0,      # mean frame difference that counts as "moving"
        "audio_db": -45.0,        # audio peak above this counts as "sound"
        "content_seconds": 8,     # content must continue this long to start recording
    },
}
DEFAULT_RECORD_SECONDS_NO_LIMIT = 3 * 3600   # plan ch.7: no end time -> assume 3 hours

# obsws-python prints a full traceback for every failed connection attempt while OBS
# is starting or gone; OBS Record reports those itself, so keep its logger quiet.
logging.getLogger("obsws_python").setLevel(logging.CRITICAL)


class OBSRecordError(Exception):
    """An error whose message is shown to the user as-is (Japanese)."""


# ---------------------------------------------------------------- settings

def load_settings() -> dict:
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}
    merged = json.loads(json.dumps(DEFAULTS))
    for k, v in data.items():
        if k == "detector" and isinstance(v, dict):
            merged["detector"].update(v)
        else:
            merged[k] = v
    if merged.get("quality") not in QUALITY_PRESETS:
        merged["quality"] = DEFAULTS["quality"]
    if merged.get("fps") not in FPS_CHOICES:
        merged["fps"] = DEFAULTS["fps"]
    if merged.get("format") not in FORMATS:
        merged["format"] = DEFAULTS["format"]
    return merged


def save_settings(data: dict) -> None:
    APP_SUPPORT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, SETTINGS_FILE)


def update_settings(**changes) -> dict:
    s = load_settings()
    s.update(changes)
    save_settings(s)
    return s


# ---------------------------------------------------------------- presets

def video_kbps(quality: str, fps: int) -> int:
    if fps == 60:
        return FPS60_KBPS[quality]
    return QUALITY_PRESETS[quality][4]


def profile_name(quality: str, fps: int, fmt: str) -> str:
    """OBS profile for a combination. 30 fps + MKV keeps the v0.x names."""
    name = QUALITY_PRESETS[quality][1]
    if fps == 60:
        name += "_60"
    if fmt == "mp4":
        name += "_mp4"
    return name


def all_profiles():
    for q in QUALITY_ORDER:
        for fps in FPS_CHOICES:
            for fmt in FORMATS:
                yield q, fps, fmt, profile_name(q, fps, fmt)


def describe_short(quality: str, fps: int, fmt: str) -> str:
    return f"{QUALITY_PRESETS[quality][0]} / {fps}コマ / {FORMATS[fmt]}"


def describe(quality: str, fps: int, fmt: str) -> str:
    return (f"{QUALITY_PRESETS[quality][0]} / {fps}コマ / {FORMATS[fmt]} "
            f"（{video_kbps(quality, fps) / 1000:g} Mbps）")


# ---------------------------------------------------------------- disk space

def recording_bytes(quality: str, fps: int, seconds: float) -> int:
    kbps = video_kbps(quality, fps) + AUDIO_BITRATE_KBPS
    return int(kbps * 1000 / 8 * seconds)


def required_bytes(quality: str, fps: int, fmt: str, seconds: float) -> int:
    """Recording size + 10% margin; MKV->MP4 temporarily needs about twice that."""
    size = recording_bytes(quality, fps, seconds) * 1.1
    if fmt == "mkv_mp4":
        size *= 2
    return int(size)


def free_bytes(folder: str) -> int:
    p = Path(folder)
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(p).free


def fmt_bytes(n: float) -> str:
    gb = n / 1e9
    if gb >= 100:
        return f"{gb:.0f} GB"
    if gb >= 1:
        return f"{gb:.1f} GB"
    return f"{n / 1e6:.0f} MB"


def fmt_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


def volume_of(folder: str) -> str:
    """'/Volumes/XYZ' for external disks, '/' for the internal one."""
    parts = Path(folder).resolve().parts
    if len(parts) >= 3 and parts[1] == "Volumes":
        return str(Path(*parts[:3]))
    return "/"


def disk_label(folder: str) -> str:
    """Which disk the free-space figure is about, in words."""
    vol = volume_of(folder)
    return "内蔵ディスク" if vol == "/" else f"外付け「{Path(vol).name}」"


# ---------------------------------------------------------------- file names

def sanitize_title(title: str) -> str:
    t = (title or "").strip()
    t = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", t)
    t = t.replace("%", "％")          # % is OBS's placeholder character
    return t[:80]


def filename_format(title: str) -> str:
    """Plan Q3: date_time (e.g. 2026-11-28_2130); a title, if given, goes in front."""
    t = sanitize_title(title)
    base = "%CCYY-%MM-%DD_%hh%mm"
    return f"{t}_{base}" if t else base


def filename_preview(title: str, fmt: str, when: datetime = None) -> str:
    when = when or datetime.now()
    t = sanitize_title(title)
    stamp = when.strftime("%Y-%m-%d_%H%M")
    ext = "mp4"
    return f"{t}_{stamp}.{ext}" if t else f"{stamp}.{ext}"


# ---------------------------------------------------------------- OBS process

def obs_version() -> str:
    with open(OBS_APP / "Contents" / "Info.plist", "rb") as f:
        return plistlib.load(f).get("CFBundleShortVersionString", "0.0.0")


def obs_is_running() -> bool:
    r = subprocess.run(["pgrep", "-x", "OBS"], capture_output=True)
    return r.returncode == 0


def launch_obs_minimized() -> None:
    """Start OBS hidden in the menu bar. Does nothing if it is already running."""
    if obs_is_running():
        return
    if not OBS_APP.exists():
        raise OBSRecordError("OBS が見つかりません。先にセットアップを実行してください。")
    subprocess.run(
        ["open", "-g", "-a", str(OBS_APP), "--args",
         "--minimize-to-tray",
         "--disable-updater",
         "--disable-shutdown-check",       # never stop at the "safe mode?" dialog
         "--disable-missing-files-check"],
        check=True,
    )


def quit_obs(timeout: float = 30.0) -> None:
    if not obs_is_running():
        return
    subprocess.run(["osascript", "-e", 'tell application "OBS" to quit'],
                   capture_output=True)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not obs_is_running():
            return
        time.sleep(0.5)
    raise OBSRecordError("OBS を終了できませんでした。録画中でないか確認してください。")


# ---------------------------------------------------------------- connection

def connect(timeout: float = 60.0, log=print):
    """Connect to obs-websocket, retrying while OBS starts up. Returns ReqClient."""
    import obsws_python as obs

    s = load_settings()
    port = int(s.get("ws_port", 4455))
    password = s.get("ws_password", "")
    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        try:
            # 30 s: stopping a long MP4 recording can take a while to answer
            client = obs.ReqClient(host="localhost", port=port,
                                   password=password, timeout=30)
            client.get_version()
            return client
        except Exception as e:      # OBS still starting
            last_err = e
            time.sleep(1.0)
    raise OBSRecordError(
        f"OBS に接続できませんでした（ポート {port}）。\n"
        f"最後のエラー: {type(last_err).__name__}: {last_err}"
    )


def event_client(subs):
    import obsws_python as obs
    s = load_settings()
    # the timeout only applies while connecting; the event thread then waits without one
    return obs.EventClient(host="localhost", port=int(s.get("ws_port", 4455)),
                           password=s.get("ws_password", ""), subs=subs, timeout=10)


# ---------------------------------------------------------------- scene / sources

def _names(items, key):
    return [i[key] if isinstance(i, dict) else getattr(i, key) for i in items]


def ensure_scene_collection(client, log=print) -> None:
    resp = client.get_scene_collection_list()
    if resp.current_scene_collection_name == SCENE_COLLECTION:
        return
    if SCENE_COLLECTION in resp.scene_collections:
        client.set_current_scene_collection(SCENE_COLLECTION)
    else:
        client.create_scene_collection(SCENE_COLLECTION)
    time.sleep(2.0)   # OBS reloads everything on collection switch
    log(f"シーンコレクションを「{SCENE_COLLECTION}」に切り替えました")


def ensure_scene(client, log=print) -> None:
    scenes = _names(client.get_scene_list().scenes, "sceneName")
    if SCENE_NAME not in scenes:
        client.create_scene(SCENE_NAME)
        log(f"シーン「{SCENE_NAME}」を作成しました")
    client.set_current_program_scene(SCENE_NAME)


def _pick_kind(client, candidates):
    kinds = client.get_input_kind_list(False).input_kinds
    for k in candidates:
        if k in kinds:
            return k
    raise OBSRecordError(f"OBS に必要なソースの種類がありません: {candidates}\n利用可能: {kinds}")


def _find_device(client, input_name, prop_name, log=print):
    items = client.get_input_properties_list_property_items(input_name, prop_name).property_items
    log(f"  「{input_name}」で見つかったデバイス:")
    for it in items:
        log(f"    - {it.get('itemName')}  [{it.get('itemValue')}]")
    for it in items:
        if DEVICE_KEYWORD in str(it.get("itemName", "")).lower():
            return it
    return None


def _ensure_input(client, name, kind, log=print):
    existing = {i["inputName"]: i for i in client.get_input_list().inputs}
    if name in existing:
        return
    client.create_input(SCENE_NAME, name, kind, {}, True)
    log(f"ソース「{name}」を作成しました（{kind}）")
    time.sleep(1.0)


def ensure_elgato_sources(client, log=print) -> dict:
    """Create/refresh Elgato video + audio inputs. Returns info dict."""
    info = {}

    # ---- video
    vkind = _pick_kind(client, ["av_capture_input_v2", "av_capture_input"])
    _ensure_input(client, VIDEO_INPUT_NAME, vkind, log)
    dev = _find_device(client, VIDEO_INPUT_NAME, "device", log)
    if dev is None:
        raise OBSRecordError(
            "Elgato 4K S の映像が見つかりません。\n"
            "・USB ケーブルが接続されているか\n"
            "・ほかのアプリ（字幕メーカーなど）が Elgato を使っていないか\n"
            "を確認してください。")
    try:
        presets = client.get_input_properties_list_property_items(
            VIDEO_INPUT_NAME, "preset").property_items
        log("  映像プリセット候補: " + ", ".join(str(p.get("itemValue")) for p in presets))
    except Exception as e:
        log(f"  映像プリセット一覧の取得に失敗（続行）: {type(e).__name__}: {e}")
    client.set_input_settings(VIDEO_INPUT_NAME, {
        "device": dev["itemValue"],
        "device_name": dev["itemName"],
        "use_preset": True,
        "preset": "AVCaptureSessionPreset3840x2160",
    }, True)
    info["video_device"] = dev["itemName"]

    # fit the video to the 4K canvas whatever the input size is
    item_id = client.get_scene_item_id(SCENE_NAME, VIDEO_INPUT_NAME).scene_item_id
    client.set_scene_item_transform(SCENE_NAME, item_id, {
        "boundsType": "OBS_BOUNDS_SCALE_INNER",
        "boundsWidth": float(CANVAS_W), "boundsHeight": float(CANVAS_H),
        "boundsAlignment": 0, "alignment": 5,
        "positionX": 0.0, "positionY": 0.0,
    })

    # ---- audio
    akind = _pick_kind(client, ["coreaudio_input_capture"])
    _ensure_input(client, AUDIO_INPUT_NAME, akind, log)
    adev = _find_device(client, AUDIO_INPUT_NAME, "device_id", log)
    if adev is None:
        raise OBSRecordError(
            "Elgato 4K S の音声が見つかりません。USB ケーブルの接続を確認してください。")
    client.set_input_settings(AUDIO_INPUT_NAME, {"device_id": adev["itemValue"]}, True)
    client.set_input_mute(AUDIO_INPUT_NAME, False)
    info["audio_device"] = adev["itemName"]

    # ---- mute OBS's global mic/desktop audio so only Elgato is recorded
    special = client.get_special_inputs()
    for attr in ("desktop1", "desktop2", "mic1", "mic2", "mic3", "mic4"):
        name = getattr(special, attr, None)
        if name:
            client.set_input_mute(name, True)
            log(f"  OBS 標準の音声「{name}」をミュートしました（Elgato の音だけを録音）")

    return info


# ---------------------------------------------------------------- recording settings

def apply_recording_settings(client, quality: str, fps: int, fmt: str, log=print) -> None:
    """Switch to the OBS profile for this quality / fps / format combination."""
    profile = profile_name(quality, fps, fmt)
    resp = client.get_profile_list()
    if resp.current_profile_name != profile:
        if profile not in resp.profiles:
            raise OBSRecordError(
                f"OBS に録画設定「{profile}」がありません。\n"
                "「1_セットアップ.command」をもう一度実行してください。")
        client.set_current_profile(profile)
        time.sleep(1.5)
    log(f"録画設定: {describe(quality, fps, fmt)}")


def apply_quality(client, key: str, log=print) -> None:
    """v0.x compatibility (connection test): 30 fps, MKV->MP4."""
    apply_recording_settings(client, key, 30, "mkv_mp4", log=log)


def apply_save_target(client, folder: str, filename_fmt: str, log=print) -> None:
    Path(folder).mkdir(parents=True, exist_ok=True)
    try:
        client.set_record_directory(folder)
    except Exception:
        client.set_profile_parameter("AdvOut", "RecFilePath", folder)
    client.set_profile_parameter("Output", "FilenameFormatting", filename_fmt)
    log(f"保存先: {folder}")
    log(f"ファイル名の形式: {filename_fmt}")
