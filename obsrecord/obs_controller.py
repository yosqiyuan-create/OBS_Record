#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
obs_controller.py — OBS Record: everything that talks to OBS

  - keeps OBS running (hidden) and connected; reconnects / relaunches if it dies
  - sets up the scene and Elgato sources after every (re)connection
  - start / stop recording (double start is refused)
  - recording-settings, save folder and file name
  - preview window (OBS projector, video only) open / close
  - Elgato audio level (for the meter and the movie-start detector)
  - small grayscale snapshots of the video (for the movie-start detector)
  - waiting for the MKV -> MP4 remux to finish

All OBS requests go through one lock, because the websocket client is not
thread-safe. Results are reported to the UI through post(kind, payload).
"""

import base64
import io
import math
import subprocess
import threading
import time
from pathlib import Path

import obs_common as oc


class ObsController:
    def __init__(self, post, log):
        self.post = post            # post(kind, payload) -> UI thread
        self.log = log
        self.lock = threading.RLock()
        self.client = None
        self.events = None
        self.state = "starting"     # starting / connecting / connected / disconnected / obs_closed
        self.sources_ok = None      # None unknown, True ok, False error
        self.recording = False
        self.output_duration_ms = 0
        self.output_bytes = 0
        self.audio_db = None        # Elgato audio peak in dB (None = unknown)
        self.audio_time = 0.0
        self.projector_open = False
        self._expect_stop = False
        self._stopping_app = False
        self._suspend_monitor = False
        self._thread = threading.Thread(target=self._monitor_loop, daemon=True)

    # ------------------------------------------------------------ lifecycle

    def start(self):
        self._thread.start()

    def close(self, quit_obs=True):
        """Called when the app closes."""
        self._stopping_app = True
        self._close_events()
        if quit_obs and not self.recording:
            try:
                oc.quit_obs(timeout=20)
            except Exception as e:
                self.log(f"OBS の終了に失敗: {e}")

    def _set_state(self, state, detail=""):
        if state != self.state:
            self.state = state
            self.post("conn_state", (state, detail))

    def _monitor_loop(self):
        while not self._stopping_app:
            if self._suspend_monitor:
                time.sleep(0.5)
                continue
            if self.client is None:
                self._try_connect()
                continue
            try:
                with self.lock:
                    st = self.client.get_record_status()
                was = self.recording
                self.recording = bool(st.output_active)
                self.output_duration_ms = st.output_duration or 0
                self.output_bytes = st.output_bytes or 0
                self.post("rec_status", {"active": self.recording,
                                         "duration_ms": self.output_duration_ms,
                                         "bytes": self.output_bytes})
                if was and not self.recording:
                    # expected=False: OBS stopped by itself (disk full, encoder error, ...)
                    # expected=True : our stop request; the UI only acts if it is still
                    #                 showing "recording" (e.g. the stop request errored)
                    self.post("rec_stopped", {"expected": self._expect_stop})
            except Exception as e:
                self._lost_connection(e)
                continue
            if self.events is not None and not self.events.worker.is_alive():
                self.log("音声メーター用の接続が切れたため、つなぎ直します")
                self._close_events()
                self._start_events()
            time.sleep(1.0)

    def _try_connect(self):
        if self._stopping_app:
            return
        self._set_state("connecting")
        try:
            if not oc.obs_is_running():
                self.log("OBS を起動します（画面は表示しません）")
                oc.launch_obs_minimized()
            client = oc.connect(timeout=60, log=self.log)
        except Exception as e:
            self._set_state("disconnected", str(e))
            self.post("conn_failed", e)
            time.sleep(5)
            return
        with self.lock:
            self.client = client
        v = client.get_version()
        self.log(f"OBS {v.obs_version} に接続しました")
        self._start_events()
        self._set_state("connected")
        self.setup_sources()

    def _lost_connection(self, err):
        with self.lock:
            self.client = None
        self._close_events()
        was_recording = self.recording
        self.recording = False
        self.projector_open = False
        if self._stopping_app:
            return
        if not oc.obs_is_running():
            self._set_state("obs_closed", str(err))
        else:
            self._set_state("disconnected", str(err))
        self.post("conn_lost", {"was_recording": was_recording, "error": err})
        time.sleep(3)

    def setup_sources(self):
        """Scene collection, scene and Elgato sources. Errors are reported, not raised."""
        try:
            with self.lock:
                oc.ensure_scene_collection(self.client, log=self.log)
                oc.ensure_scene(self.client, log=self.log)
                info = oc.ensure_elgato_sources(self.client, log=lambda m: None)
            self.sources_ok = True
            self.post("sources_ok", info)
        except Exception as e:
            self.sources_ok = False
            self.post("sources_failed", e)

    # ------------------------------------------------------------ events (audio meter, record state)

    def _start_events(self):
        try:
            from obsws_python import Subs
            ev = oc.event_client(Subs.LOW_VOLUME | Subs.INPUTVOLUMEMETERS)
            ev.callback.register([self.on_input_volume_meters,
                                  self.on_record_state_changed,
                                  self.on_exit_started])
            self.events = ev
        except Exception as e:
            self.events = None
            self.log(f"音声メーター用の接続に失敗しました（録画には影響しません）: {e}")

    def _close_events(self):
        ev, self.events = self.events, None
        if ev is not None:
            try:
                ev.base_client.ws.close()
            except Exception:
                pass

    # (an exception inside a callback would end the event thread, so each one is guarded)
    def on_input_volume_meters(self, data):
        try:
            for inp in getattr(data, "inputs", []) or []:
                if inp.get("inputName") != oc.AUDIO_INPUT_NAME:
                    continue
                peak = 0.0
                for ch in inp.get("inputLevelsMul") or []:
                    if len(ch) >= 2:
                        peak = max(peak, float(ch[1]))
                self.audio_db = 20 * math.log10(peak) if peak > 0 else -100.0
                self.audio_time = time.time()
        except Exception:
            pass

    def on_record_state_changed(self, data):
        try:
            state = getattr(data, "output_state", "")
            if state == "OBS_WEBSOCKET_OUTPUT_STOPPED":
                self.post("rec_file", getattr(data, "output_path", None))
        except Exception:
            pass

    def on_exit_started(self, data):
        if not self._stopping_app:
            self.log("OBS が終了しようとしています")

    def audio_level(self):
        """Current Elgato audio peak dB, or None if no meter data for 3 s."""
        if self.audio_db is None or time.time() - self.audio_time > 3:
            return None
        return self.audio_db

    # ------------------------------------------------------------ requests (call from worker threads)

    def _require(self):
        if self.client is None or self.state != "connected":
            raise oc.OBSRecordError("OBS に接続されていません。接続が戻るまでお待ちください。")
        return self.client

    def is_recording_now(self) -> bool:
        with self.lock:
            return bool(self._require().get_record_status().output_active)

    def start_recording(self, quality, fps, fmt, folder, title):
        with self.lock:
            c = self._require()
            if c.get_record_status().output_active:
                raise oc.OBSRecordError("すでに録画中です（二重に録画は開始しません）。")
            if self.sources_ok is False:
                self.setup_sources()
                if self.sources_ok is False:
                    raise oc.OBSRecordError(
                        "Elgato 4K S が見つからないため録画を開始できません。\n"
                        "USB ケーブルと、ほかのアプリが Elgato を使っていないかを確認してください。")
            oc.apply_recording_settings(c, quality, fps, fmt, log=self.log)
            oc.apply_save_target(c, folder, oc.filename_format(title), log=lambda m: None)
            self._expect_stop = False
            c.start_record()
            self.recording = True
        self.log(f"録画を開始しました（{oc.describe(quality, fps, fmt)}）")

    def apply_record_directory(self, folder):
        """Point OBS's recording folder at `folder` now (settings change / reconnect).
        While recording, OBS keeps the current file; the folder is used from the next one."""
        Path(folder).mkdir(parents=True, exist_ok=True)
        with self.lock:
            c = self._require()
            if c.get_record_status().output_active:
                return "recording"
            try:
                c.set_record_directory(folder)
            except Exception:
                c.set_profile_parameter("AdvOut", "RecFilePath", folder)
        return "applied"

    def stop_recording(self):
        with self.lock:
            c = self._require()
            if not c.get_record_status().output_active:
                self.recording = False
                return None
            self._expect_stop = True
            resp = c.stop_record()
            self.recording = False
        path = getattr(resp, "output_path", None)
        self.log(f"録画を停止しました: {path}")
        return path

    def open_projector(self):
        with self.lock:
            c = self._require()
            # monitorIndex -1 = a normal window (projectorGeometry must be left out)
            c.send("OpenSourceProjector", {"sourceName": oc.VIDEO_INPUT_NAME, "monitorIndex": -1})
        self.projector_open = True

    def close_projector(self) -> bool:
        """
        obs-websocket cannot close projectors, so the window is closed through
        macOS accessibility (System Events). Needs the Accessibility permission;
        returns False if that is not possible.
        """
        script = (
            'tell application "System Events" to tell process "OBS"\n'
            f'  repeat with w in (every window whose name contains "{oc.VIDEO_INPUT_NAME}")\n'
            '    click (first button of w whose subrole is "AXCloseButton")\n'
            '  end repeat\n'
            'end tell'
        )
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True,
                           timeout=20)
        if r.returncode == 0:
            self.projector_open = False
            return True
        self.log(f"プレビューの窓を自動で閉じられませんでした: {r.stderr.strip()}")
        return False

    def snapshot_gray(self, width=160, height=90):
        """Small grayscale snapshot of the Elgato video as (width, height, bytes)."""
        from PIL import Image
        with self.lock:
            c = self._require()
            resp = c.get_source_screenshot(oc.VIDEO_INPUT_NAME, "jpg", width, height, 60)
        data = resp.image_data
        b64 = data.split(",", 1)[1] if "," in data else data
        img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("L")
        if img.size != (width, height):
            img = img.resize((width, height))
        return width, height, img.tobytes()

    # ------------------------------------------------------------ after recording

    @staticmethod
    def wait_for_remux(mkv_path: str, timeout: float = 1800, stable_sec: float = 5.0,
                       sleep=time.sleep, now=time.time):
        """Wait for OBS's automatic MKV -> MP4 remux. Returns the MP4 path or None."""
        mkv = Path(mkv_path)
        if mkv.suffix.lower() != ".mkv":
            return str(mkv) if mkv.exists() else None
        mp4 = mkv.with_suffix(".mp4")
        deadline = now() + timeout
        last_size, stable_since = -1, None
        while now() < deadline:
            if mp4.exists():
                size = mp4.stat().st_size
                if size > 0 and size == last_size:
                    stable_since = stable_since or now()
                    if now() - stable_since >= stable_sec:
                        return str(mp4)
                else:
                    stable_since = None
                last_size = size
            sleep(1.0)
        return None

    # ------------------------------------------------------------ shutdown support

    def prepare_for_mac_shutdown(self):
        """Stop the monitor from relaunching OBS and quit OBS cleanly."""
        self._stopping_app = True
        self._close_events()
        try:
            oc.quit_obs(timeout=30)
        except Exception as e:
            self.log(f"OBS の終了に失敗しました（電源オフは続行）: {e}")
