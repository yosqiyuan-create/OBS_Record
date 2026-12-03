#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
detector.py — OBS Record: experimental movie-start detection (plan v1.5, ch.4)

How it decides:
  1. "idle" first: the picture is black, or nothing moves and there is no sound
     (black screen, paused menu, stand-by). Until idle has been seen once,
     nothing is started — so a movie that is already playing does not trigger.
  2. then "content": picture not black, moving, and sound above the threshold,
     continuously for `content_seconds`. -> start recording.

Honest limits (also in README): trailers / logos / menus with motion and music
can trigger it early; the seconds before detection are not recorded; the end
of the movie is NOT detected (use the time limit or stop manually).
"""

import threading
import time


def frame_stats(pixels: bytes, prev: bytes = None):
    """Mean brightness (0-255) and mean absolute difference to the previous frame."""
    n = len(pixels)
    if n == 0:
        return 0.0, 0.0
    mean = sum(pixels) / n
    if prev is None or len(prev) != n:
        return mean, 0.0
    # sample every 4th pixel to keep it light
    step = 4
    diff = sum(abs(pixels[i] - prev[i]) for i in range(0, n, step)) / len(range(0, n, step))
    return mean, diff


class MovieStartDetector:
    """Pure decision logic (unit-testable)."""

    def __init__(self, cfg: dict):
        self.dark_level = float(cfg.get("dark_level", 18))
        self.motion_level = float(cfg.get("motion_level", 3.0))
        self.audio_db = float(cfg.get("audio_db", -45.0))
        self.content_seconds = float(cfg.get("content_seconds", 8))
        self.prev = None
        self.armed = False
        self.content_since = None

    def feed(self, pixels: bytes, audio_db, now: float):
        """Returns (status_text, triggered)."""
        mean, motion = frame_stats(pixels, self.prev)
        first = self.prev is None
        self.prev = pixels
        dark = mean <= self.dark_level
        moving = (not first) and motion >= self.motion_level
        sound = audio_db is not None and audio_db >= self.audio_db

        pic = "真っ黒" if dark else ("動きあり" if moving else "動きなし")
        snd = "音なし" if audio_db is None or not sound else "音あり"
        detail = f"映像: {pic}（明るさ {mean:.0f} / 動き {motion:.1f}）・{snd}" + (
            f"（{audio_db:.0f} dB）" if audio_db is not None else "")

        if first:
            return "準備中… " + detail, False

        idle = dark or (not moving and not sound)
        content = (not dark) and moving and sound

        if idle:
            self.armed = True
            self.content_since = None
            return "映画の開始を待っています。" + detail, False
        if not self.armed:
            return ("まず黒い画面か止まった画面を待っています"
                    "（すでに再生中の映像では開始しません）。" + detail), False
        if content:
            if self.content_since is None:
                self.content_since = now
            held = now - self.content_since
            if held >= self.content_seconds:
                return "映画の開始を検知しました。" + detail, True
            return f"映画らしい映像を確認中（{held:.0f}/{self.content_seconds:.0f} 秒）。" + detail, False
        self.content_since = None
        return "映画の開始を待っています。" + detail, False


class DetectorThread:
    """Feeds snapshots + audio level to MovieStartDetector until triggered/stopped/timeout."""

    def __init__(self, controller, cfg: dict, wait_limit_sec: float, post):
        self.controller = controller
        self.cfg = cfg
        self.wait_limit_sec = wait_limit_sec
        self.post = post
        self.stop_event = threading.Event()
        self.started_at = time.time()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()

    def remaining(self):
        return max(0.0, self.wait_limit_sec - (time.time() - self.started_at))

    def _run(self):
        det = MovieStartDetector(self.cfg)
        interval = float(self.cfg.get("interval_sec", 2.0))
        errors = 0
        while not self.stop_event.is_set():
            if self.remaining() <= 0:
                self.post("detect_timeout", None)
                return
            try:
                _, _, pixels = self.controller.snapshot_gray()
                status, triggered = det.feed(pixels, self.controller.audio_level(), time.time())
                errors = 0
                self.post("detect_status", status)
                if triggered:
                    self.post("detect_trigger", None)
                    return
            except Exception as e:
                errors += 1
                self.post("detect_status", f"映像を取得できません（{type(e).__name__}: {e}）")
                if errors == 30:
                    self.post("detect_problem", e)
            self.stop_event.wait(interval)
