#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
obs_common.py — OBS Record shared module (v0.2)

Everything needed to drive OBS without the user touching OBS:
  - paths and settings file
  - quality presets
  - launching OBS minimized
  - connecting via obs-websocket
  - creating the scene collection / scene / Elgato sources
  - applying quality (profile), save folder and file name

The later GUI app imports this same module.
"""

import json
import os
import plistlib
import subprocess
import time
from pathlib import Path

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
FPS = 30
HEVC_ENCODER_ID = "com.apple.videotoolbox.videoencoder.ave.hevc"
AUDIO_BITRATE_KBPS = 192

# key -> (label, profile name, output width, output height, video kbps)
QUALITY_PRESETS = {
    "4k_high": ("4K 高画質", "OBSRecord_4K_High", 3840, 2160, 40000),
    "4k_std":  ("4K 標準",   "OBSRecord_4K_Std",  3840, 2160, 25000),
    "1080p":   ("1080p",     "OBSRecord_1080p",   1920, 1080, 12000),
}
DEFAULT_QUALITY = "4k_std"


class OBSRecordError(Exception):
    """An error whose message is shown to the user as-is (Japanese)."""


# ---------------------------------------------------------------- settings

def load_settings() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def save_settings(data: dict) -> None:
    APP_SUPPORT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, SETTINGS_FILE)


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
            client = obs.ReqClient(host="localhost", port=port,
                                   password=password, timeout=5)
            client.get_version()
            return client
        except Exception as e:      # OBS still starting
            last_err = e
            time.sleep(1.0)
    raise OBSRecordError(
        f"OBS に接続できませんでした（ポート {port}）。\n"
        f"最後のエラー: {type(last_err).__name__}: {last_err}"
    )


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

def apply_quality(client, key: str, log=print) -> None:
    label, profile, *_ = QUALITY_PRESETS[key]
    current = client.get_profile_list().current_profile_name
    if current != profile:
        profiles = client.get_profile_list().profiles
        if profile not in profiles:
            raise OBSRecordError(
                f"OBS に画質設定「{profile}」がありません。セットアップをやり直してください。")
        client.set_current_profile(profile)
        time.sleep(1.5)
    log(f"画質を「{label}」にしました（OBS プロファイル: {profile}）")


def apply_save_target(client, folder: str, filename_format: str, log=print) -> None:
    Path(folder).mkdir(parents=True, exist_ok=True)
    try:
        client.set_record_directory(folder)
    except Exception:
        client.set_profile_parameter("AdvOut", "RecFilePath", folder)
    client.set_profile_parameter("Output", "FilenameFormatting", filename_format)
    log(f"保存先: {folder}")
    log(f"ファイル名の形式: {filename_format}")


def required_bytes(quality_key: str, seconds: float, mkv_to_mp4: bool = True) -> int:
    """Disk space needed: recording + 10% margin, x2 while MKV is remuxed to MP4."""
    kbps = QUALITY_PRESETS[quality_key][4] + AUDIO_BITRATE_KBPS
    size = kbps * 1000 / 8 * seconds
    size *= 1.1
    if mkv_to_mp4:
        size *= 2
    return int(size)
