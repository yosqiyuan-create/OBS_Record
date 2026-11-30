#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_connect_record.py — OBS Record stage 1 test

Without touching the OBS window:
  1. start OBS minimized (or use the running one) and connect
  2. create the scene collection, scene and Elgato video/audio sources
  3. select "4K 標準", set a test save folder and file name
  4. record 5 seconds, stop, wait for the MP4 remux
  5. inspect the MP4 with ffprobe (resolution, codec, fps, audio)
"""

import json
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import obs_common as oc  # noqa: E402

TEST_DIR = Path.home() / "Movies" / "OBS Record テスト"
RECORD_SECONDS = 5


def log(msg=""):
    print(msg, flush=True)


def step(n, title):
    log("")
    log(f"【{n}】{title}")


def probe(path: Path) -> None:
    ffprobe = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
    if not Path(ffprobe).exists():
        log("  （ffprobe が無いため中身の確認は省略）")
        return
    r = subprocess.run([ffprobe, "-v", "error", "-show_streams", "-show_format",
                        "-of", "json", str(path)], capture_output=True, text=True)
    if r.returncode != 0:
        log("  ffprobe エラー:\n" + r.stderr)
        return
    data = json.loads(r.stdout)
    for s in data.get("streams", []):
        if s.get("codec_type") == "video":
            log(f"  映像: {s.get('codec_name')}  {s.get('width')}×{s.get('height')}  "
                f"{s.get('avg_frame_rate')} fps")
        elif s.get("codec_type") == "audio":
            log(f"  音声: {s.get('codec_name')}  {s.get('sample_rate')} Hz  "
                f"{s.get('channels')} ch")
    fmt = data.get("format", {})
    log(f"  長さ: {float(fmt.get('duration', 0)):.1f} 秒  "
        f"ビットレート: {int(fmt.get('bit_rate', 0)) / 1e6:.1f} Mbps")


def main() -> int:
    step(1, "OBS を最小化した状態で起動")
    was_running = oc.obs_is_running()
    oc.launch_obs_minimized()
    log("  OBS は起動済みでした" if was_running else "  OBS を起動しました")

    step(2, "obs-websocket で接続")
    client = oc.connect(log=log)
    v = client.get_version()
    log(f"  接続成功: OBS {v.obs_version} / websocket {v.obs_web_socket_version}")

    step(3, "シーンと Elgato の映像・音声を自動登録")
    oc.ensure_scene_collection(client, log=log)
    oc.ensure_scene(client, log=log)
    info = oc.ensure_elgato_sources(client, log=log)
    log(f"  映像デバイス: {info['video_device']}")
    log(f"  音声デバイス: {info['audio_device']}")

    step(4, "画質・保存先・ファイル名を設定")
    oc.apply_quality(client, "4k_std", log=log)
    oc.apply_save_target(client, str(TEST_DIR), "テスト_%CCYY-%MM-%DD_%hh-%mm-%ss", log=log)
    log("  OBS 側の確認:")
    for cat, name in [("AdvOut", "RecEncoder"), ("AdvOut", "RecFormat2"),
                      ("AdvOut", "RecFilePath"), ("Output", "FilenameFormatting"),
                      ("Video", "AutoRemux")]:
        try:
            val = client.get_profile_parameter(cat, name).parameter_value
        except Exception as e:
            val = f"(取得失敗 {type(e).__name__}: {e})"
        log(f"    {cat}/{name} = {val}")
    vs = client.get_video_settings()
    log(f"    映像: 基本 {vs.base_width}×{vs.base_height} → 出力 "
        f"{vs.output_width}×{vs.output_height}  "
        f"{vs.fps_numerator / vs.fps_denominator:.0f} fps")

    step(5, f"{RECORD_SECONDS} 秒録画")
    if client.get_record_status().output_active:
        raise oc.OBSRecordError("すでに録画中です。テストを中止しました。")
    client.start_record()
    for i in range(RECORD_SECONDS):
        time.sleep(1)
        st = client.get_record_status()
        log(f"  録画中… {i + 1} 秒（{st.output_bytes / 1e6:.1f} MB）")
    resp = client.stop_record()
    mkv = Path(resp.output_path)
    log(f"  停止しました: {mkv}")

    step(6, "MP4 への自動変換を待つ")
    mp4 = mkv.with_suffix(".mp4")
    deadline = time.time() + 60
    last = -1
    while time.time() < deadline:
        if mp4.exists():
            size = mp4.stat().st_size
            if size > 0 and size == last:
                break
            last = size
        time.sleep(1)
    if mp4.exists():
        log(f"  MP4 ができました: {mp4}（{mp4.stat().st_size / 1e6:.1f} MB）")
        probe(mp4)
    else:
        log("  ⚠️ 60 秒待っても MP4 ができませんでした。MKV を確認します。")
        if mkv.exists():
            log(f"  MKV: {mkv}（{mkv.stat().st_size / 1e6:.1f} MB）")
            probe(mkv)

    log("")
    log("✅ 段階1のテストが最後まで通りました。")
    log(f"   テスト動画のフォルダ: {TEST_DIR}")
    subprocess.run(["open", str(TEST_DIR)])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except oc.OBSRecordError as e:
        log("")
        log("❌ " + str(e))
        log("")
        log("---- エラーの詳細（全文） ----")
        log(traceback.format_exc())
        sys.exit(1)
    except Exception:
        log("")
        log("❌ 予期しないエラーが発生しました。全文:")
        log(traceback.format_exc())
        sys.exit(1)
