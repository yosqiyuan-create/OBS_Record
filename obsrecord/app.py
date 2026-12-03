#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
app.py — OBS Record main window

OBS runs hidden in the menu bar; everything is operated from this window.
Plan v1.5: F1 one-button recording, F2 preview, F3 save folder / file name,
F4 quality, F5 schedule, F6 time limit, F7 movie-start detection (experimental),
F8 shutdown after recording, F9 status, F10 frame rate, F11 format, F12 first-run check.
"""

import queue
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox

sys.path.insert(0, str(Path(__file__).resolve().parent))

import obs_common as oc                      # noqa: E402
import permissions                           # noqa: E402
import schedule_util as su                   # noqa: E402
from detector import DetectorThread          # noqa: E402
from dialogs import SaveConfirmDialog, CountdownDialog, SettingsDialog   # noqa: E402
from keep_awake import KeepAwake             # noqa: E402
from obs_controller import ObsController     # noqa: E402
from ui_kit import (BG, PANEL, PANEL2, FG, SUB, OK, WARN, ERR, ERR_BG, WARN_BG,   # noqa: E402
                    BTN, BTN_HOVER, BTN_SELECTED, BTN_SELECTED_HOVER, REC, REC_HOVER,
                    STOP, STOP_HOVER, GREEN, GREEN_HOVER, FONT, FONT_SMALL, FONT_BOLD,
                    FONT_TITLE, FONT_BIG, FONT_CLOCK, MONO, LabelButton, show_exception,
                    ErrorDialog, AutoScrollFrame)

QUICK_STOPS = [("2時間", 120), ("2時間30分", 150), ("3時間", 180)]


class Section(tk.Frame):
    def __init__(self, master, title):
        super().__init__(master, bg=PANEL, padx=14, pady=8)
        tk.Label(self, text=title, bg=PANEL, fg=SUB, font=FONT_SMALL, anchor="w").pack(fill="x")
        self.body = tk.Frame(self, bg=PANEL)
        self.body.pack(fill="both", expand=True, pady=(4, 0))


class App:
    def __init__(self):
        self.s = oc.load_settings()
        self.q = queue.Queue()
        self.root = tk.Tk()
        self.root.title(f"{oc.APP_NAME}  by {oc.APP_AUTHOR}  v{oc.APP_VERSION}")
        self.root.configure(bg=BG)
        self.root.geometry("1100x980")
        self.root.minsize(1000, 900)
        self.root.report_callback_exception = self._tk_exception
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        oc.LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.log_file = oc.LOG_DIR / f"{datetime.now():%Y-%m-%d}.log"

        self.ctrl = ObsController(self.post, self.log)
        self.keep_awake = KeepAwake(reason="OBS Record")
        self.rec = None                 # current recording context (dict) or None
        self.rec_busy = False           # start/stop request in flight
        self.last_rec_file = None
        self.saved_info = ""            # shown under the record buttons while stopped
        self.detector = None
        self.detect_params = None
        self.schedule = None            # dict with datetime start/end + recording params
        self.banners = {}               # key -> (text, level)
        self.tick_count = 0
        self.free_cache = None
        self.closing = False

        self._build()
        self._restore_schedule()
        self.refresh_all()
        self.ctrl.start()
        self.root.after(100, self._drain)
        self.root.after(1000, self._tick)
        self.root.after(250, self._meter_tick)
        self.log(f"{oc.APP_NAME} v{oc.APP_VERSION} を起動しました")

    # ================================================================ plumbing

    def post(self, kind, payload=None):
        self.q.put((kind, payload))

    def log(self, msg, level="info"):
        line = f"{datetime.now():%H:%M:%S}  {msg}"
        try:
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d} {line}\n")
        except Exception:
            pass
        print(line, flush=True)
        self.q.put(("log", (line, level)))

    def run_bg(self, fn, on_ok=None, context="", on_err=None):
        def work():
            try:
                res = fn()
                self.post("call", (on_ok, res))
            except Exception as e:
                self.post("error", (e, context, on_err))
        threading.Thread(target=work, daemon=True).start()

    def _tk_exception(self, exc, val, tb):
        self.log("画面処理でエラー: " + "".join(traceback.format_exception(exc, val, tb)), "error")
        show_exception(self.root, val)

    def _drain(self):
        try:
            while True:
                kind, p = self.q.get_nowait()
                handler = getattr(self, f"ev_{kind}", None)
                if handler:
                    handler(p)
        except queue.Empty:
            pass
        if not self.closing:
            self.root.after(100, self._drain)

    # ================================================================ layout

    def _build(self):
        r = self.root
        # ---- header
        head = tk.Frame(r, bg=BG)
        head.pack(fill="x", padx=18, pady=(14, 6))
        tk.Label(head, text=oc.APP_NAME, bg=BG, fg=FG, font=FONT_TITLE).pack(side="left")
        tk.Label(head, text=f"  by {oc.APP_AUTHOR}   v{oc.APP_VERSION}", bg=BG, fg=SUB,
                 font=FONT_SMALL).pack(side="left", pady=(8, 0))
        self.conn_lbl = tk.Label(head, text="● 起動中…", bg=BG, fg=WARN, font=FONT_BOLD)
        self.conn_lbl.pack(side="right")

        # ---- banners
        self.banner_frame = tk.Frame(r, bg=BG)
        self.banner_frame.pack(fill="x", padx=18)

        # the main grid lives in a frame that scrolls only if it does not fit the window
        self.scroller = AutoScrollFrame(r, bg=BG)
        main = self.scroller.inner
        main.columnconfigure(0, weight=1, uniform="c")
        main.columnconfigure(1, weight=1, uniform="c")

        # ---- record (F1)
        rec = Section(main, "録画")
        rec.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=(0, 8))
        btns = tk.Frame(rec.body, bg=PANEL)
        btns.pack(fill="x")
        self.btn_rec = LabelButton(btns, "●  録画開始", self.on_record_button, bg=REC,
                                   hover=REC_HOVER, font=FONT_BIG, pady=18, padx=10)
        self.btn_rec.pack(side="left", fill="x", expand=True)
        self.btn_stop = LabelButton(btns, "■  停止", self.on_stop_button, bg=STOP,
                                    hover=STOP_HOVER, font=FONT_BIG, pady=18, padx=10)
        self.btn_stop.pack(side="left", fill="x", expand=True, padx=(10, 0))
        st = tk.Frame(rec.body, bg=PANEL)
        st.pack(fill="x", pady=(12, 0))
        self.lamp = tk.Label(st, text="●", bg=PANEL, fg=SUB, font=("Hiragino Sans", 26))
        self.lamp.pack(side="left")
        self.rec_state_lbl = tk.Label(st, text="停止中", bg=PANEL, fg=FG, font=FONT_BOLD)
        self.rec_state_lbl.pack(side="left", padx=(6, 14))
        self.clock_lbl = tk.Label(st, text="0:00:00", bg=PANEL, fg=FG, font=FONT_CLOCK)
        self.clock_lbl.pack(side="right")
        self.rec_info_lbl = tk.Label(rec.body, text="", bg=PANEL, fg=SUB, font=FONT_SMALL,
                                     anchor="w", justify="left", wraplength=470)
        self.rec_info_lbl.pack(fill="x", pady=(8, 0))

        # ---- recording settings (F4, F10, F11) + preview (F2) + meter
        cfg = Section(main, "録画設定")
        cfg.grid(row=0, column=1, sticky="nsew", padx=(6, 0), pady=(0, 8))
        self.quality_btns = self._choice_row(cfg.body, "画質", [
            (k, oc.QUALITY_PRESETS[k][0]) for k in oc.QUALITY_ORDER], self.set_quality)
        self.fps_btns = self._choice_row(cfg.body, "コマ数", [
            (30, "30コマ"), (60, "60コマ")], self.set_fps)
        self.fmt_btns = self._choice_row(cfg.body, "形式", [
            ("mkv_mp4", "MKV→MP4"), ("mp4", "MP4")], self.set_format)
        self.cfg_note = tk.Label(cfg.body, text="", bg=PANEL, fg=SUB, font=FONT_SMALL, anchor="w",
                                 justify="left", wraplength=470)
        self.cfg_note.pack(fill="x", pady=(2, 6))
        # preview buttons and the audio meter share one row
        pv = tk.Frame(cfg.body, bg=PANEL)
        pv.pack(fill="x", pady=(4, 0))
        self.btn_preview = LabelButton(pv, "プレビュー", self.open_preview, pady=6, padx=14)
        self.btn_preview.pack(side="left")
        LabelButton(pv, "閉じる", self.close_preview, pady=6, padx=14).pack(side="left", padx=6)
        tk.Label(pv, text="音声", bg=PANEL, fg=SUB, font=FONT_SMALL).pack(side="left", padx=(10, 0))
        self.meter_w = 120
        self.meter = tk.Canvas(pv, width=self.meter_w, height=14, bg=PANEL2, highlightthickness=0)
        self.meter.pack(side="left", padx=6)
        self.meter_lbl = tk.Label(pv, text="—", bg=PANEL, fg=SUB, font=FONT_SMALL, width=7, anchor="w")
        self.meter_lbl.pack(side="left")

        # ---- save folder / title (F3)
        sv = Section(main, "保存先と録画名")
        sv.grid(row=1, column=0, sticky="nsew", padx=(0, 6), pady=(0, 8))
        fr = tk.Frame(sv.body, bg=PANEL)
        fr.pack(fill="x")
        self.folder_lbl = tk.Label(fr, text="", bg=PANEL, fg=FG, font=FONT_SMALL, anchor="w",
                                   justify="left", wraplength=360)
        self.folder_lbl.pack(side="left", fill="x", expand=True)
        LabelButton(fr, "変更…", self.choose_folder, font=FONT_SMALL, pady=6).pack(side="right")
        tr = tk.Frame(sv.body, bg=PANEL)
        tr.pack(fill="x", pady=(8, 0))
        tk.Label(tr, text="録画名", bg=PANEL, fg=FG, font=FONT_SMALL).pack(side="left")
        self.title_var = tk.StringVar(value=self.s.get("title", ""))
        tk.Entry(tr, textvariable=self.title_var, font=FONT, bg=PANEL2, fg=FG,
                 insertbackground=FG, relief="flat", highlightthickness=2,
                 highlightbackground=BTN_SELECTED, highlightcolor=WARN).pack(
            side="left", fill="x", expand=True, padx=8, ipady=3)
        self.title_var.trace_add("write", lambda *_: self._title_changed())
        self.fname_lbl = tk.Label(sv.body, text="", bg=PANEL, fg=SUB, font=FONT_SMALL, anchor="w")
        self.fname_lbl.pack(fill="x", pady=(6, 0))
        self.free_lbl = tk.Label(sv.body, text="", bg=PANEL, fg=SUB, font=FONT_SMALL, anchor="w")
        self.free_lbl.pack(fill="x", pady=(2, 0))

        # ---- time limit (F6)
        tl = Section(main, "時間指定で終了")
        tl.grid(row=1, column=1, sticky="nsew", padx=(6, 0), pady=(0, 8))
        r1 = tk.Frame(tl.body, bg=PANEL)
        r1.pack(fill="x")
        self.btn_stop_after = LabelButton(r1, "", self.toggle_stop_after, pady=8)
        self.btn_stop_after.pack(side="left")
        self.h_var = tk.StringVar(value=str(int(self.s["stop_after_minutes"]) // 60))
        self.m_var = tk.StringVar(value=str(int(self.s["stop_after_minutes"]) % 60))
        for var, unit, top in ((self.h_var, "時間", 12), (self.m_var, "分", 59)):
            tk.Spinbox(r1, from_=0, to=top, textvariable=var, width=3, font=FONT, bg=PANEL2,
                       fg=FG, buttonbackground=PANEL2, relief="flat", insertbackground=FG,
                       command=self._limit_changed).pack(side="left", padx=(12, 2))
            tk.Label(r1, text=unit, bg=PANEL, fg=FG, font=FONT_SMALL).pack(side="left")
            var.trace_add("write", lambda *_: self._limit_changed())
        r2 = tk.Frame(tl.body, bg=PANEL)
        r2.pack(fill="x", pady=(8, 0))
        for label, mins in QUICK_STOPS:
            LabelButton(r2, label, lambda m=mins: self.quick_stop(m), font=FONT_SMALL,
                        pady=6).pack(side="left", padx=(0, 6))
        self.limit_lbl = tk.Label(tl.body, text="", bg=PANEL, fg=SUB, font=FONT_SMALL, anchor="w",
                                  justify="left", wraplength=470)
        self.limit_lbl.pack(fill="x", pady=(6, 0))

        # ---- schedule (F5)
        sc = Section(main, "予約録画")
        sc.grid(row=2, column=0, sticky="nsew", padx=(0, 6), pady=(0, 8))
        r1 = tk.Frame(sc.body, bg=PANEL)
        r1.pack(fill="x")
        self.sched_start = tk.StringVar(value="21:00")
        self.sched_end = tk.StringVar(value="23:30")
        for label, var in (("開始", self.sched_start), ("終了", self.sched_end)):
            tk.Label(r1, text=label, bg=PANEL, fg=SUB, font=FONT_SMALL).pack(side="left")
            tk.Entry(r1, textvariable=var, width=6, font=FONT, bg=PANEL2, fg=FG,
                     insertbackground=FG, relief="flat", justify="center").pack(
                side="left", padx=(6, 14), ipady=3)
        r2 = tk.Frame(sc.body, bg=PANEL)
        r2.pack(fill="x", pady=(8, 0))
        self.btn_sched = LabelButton(r2, "予約する", self.set_schedule, bg=GREEN,
                                     hover=GREEN_HOVER, pady=8)
        self.btn_sched.pack(side="left")
        self.btn_unsched = LabelButton(r2, "予約を取り消す", self.cancel_schedule, pady=8)
        self.btn_unsched.pack(side="left", padx=8)
        self.sched_lbl = tk.Label(sc.body, text="", bg=PANEL, fg=SUB, font=FONT_SMALL,
                                  anchor="w", justify="left", wraplength=470)
        self.sched_lbl.pack(fill="x", pady=(6, 0))

        # ---- detection (F7) + shutdown (F8)
        dt = Section(main, "映画開始で自動録画（試験的）／終了後に電源オフ")
        dt.grid(row=2, column=1, sticky="nsew", padx=(6, 0), pady=(0, 8))
        r1 = tk.Frame(dt.body, bg=PANEL)
        r1.pack(fill="x")
        self.btn_detect = LabelButton(r1, "待機を始める", self.toggle_detect, pady=8)
        self.btn_detect.pack(side="left")
        tk.Label(r1, text="待機の上限", bg=PANEL, fg=SUB, font=FONT_SMALL).pack(side="left",
                                                                         padx=(14, 4))
        self.wait_var = tk.StringVar(value=str(self.s["detect_wait_limit_minutes"]))
        tk.Spinbox(r1, from_=5, to=600, increment=5, textvariable=self.wait_var, width=4,
                   font=FONT, bg=PANEL2, fg=FG, buttonbackground=PANEL2, relief="flat",
                   insertbackground=FG).pack(side="left")
        tk.Label(r1, text="分", bg=PANEL, fg=FG, font=FONT_SMALL).pack(side="left", padx=(2, 0))
        self.wait_var.trace_add("write", lambda *_: self._wait_changed())
        self.detect_lbl = tk.Label(dt.body, text="", bg=PANEL, fg=SUB, font=FONT_SMALL,
                                   anchor="w", justify="left", wraplength=470)
        self.detect_lbl.pack(fill="x", pady=(4, 6))
        self.btn_shutdown = LabelButton(dt.body, "", self.toggle_shutdown, pady=8)
        self.btn_shutdown.pack(anchor="w")

        # ---- log + bottom status (F9, F12): packed from the bottom up, before the main grid
        lf = tk.Frame(r, bg=PANEL2)
        lf.pack(side="bottom", fill="x", padx=18, pady=(0, 12))
        bottom = tk.Frame(r, bg=PANEL, padx=14, pady=8)
        bottom.pack(side="bottom", fill="x", padx=18, pady=(0, 6))
        self.perm_lbl = tk.Label(bottom, text="", bg=PANEL, fg=FG, font=FONT_SMALL, anchor="w")
        self.perm_lbl.pack(side="left")
        LabelButton(bottom, "初回チェック", self.first_run_check, font=FONT_SMALL,
                    pady=6).pack(side="right")
        LabelButton(bottom, "設定", self.open_settings, font=FONT_SMALL,
                    pady=6).pack(side="right", padx=8)
        LabelButton(bottom, "ログをコピー", self.copy_log, font=FONT_SMALL,
                    pady=6).pack(side="right", padx=8)

        self.log_box = tk.Text(lf, height=4, bg=PANEL2, fg=FG, font=MONO, relief="flat",
                               wrap="word", padx=8, pady=6, highlightthickness=0)
        sb = tk.Scrollbar(lf, command=self.log_box.yview)
        self.log_box.configure(yscrollcommand=sb.set, state="disabled")
        sb.pack(side="right", fill="y")
        self.log_box.pack(side="left", fill="both", expand=True)
        self.log_box.tag_configure("warn", foreground=WARN)
        self.log_box.tag_configure("error", foreground=ERR)

        self.scroller.pack(fill="both", expand=True, padx=18, pady=6)

    def _choice_row(self, parent, label, items, cb):
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", pady=2)
        tk.Label(row, text=label, bg=PANEL, fg=SUB, font=FONT_SMALL, width=6,
                 anchor="w").pack(side="left")
        btns = {}
        for key, text in items:
            b = LabelButton(row, text, lambda k=key: cb(k), font=FONT_SMALL, pady=6, padx=12)
            b.pack(side="left", padx=(0, 6))
            btns[key] = b
        return btns

    # ================================================================ refresh

    def refresh_all(self):
        self._refresh_choices()
        self._refresh_folder()
        self._refresh_limit()
        self._refresh_schedule()
        self._refresh_detect()
        self._refresh_shutdown()
        self._refresh_perm()
        self._refresh_rec()

    def _refresh_choices(self):
        locked = self.rec is not None or self.rec_busy
        for group, cur in ((self.quality_btns, self.s["quality"]),
                           (self.fps_btns, int(self.s["fps"])),
                           (self.fmt_btns, self.s["format"])):
            for key, b in group.items():
                if key == cur:
                    b.set_colors(BTN_SELECTED, BTN_SELECTED_HOVER)
                else:
                    b.set_colors(BTN, BTN_HOVER)
                b.set_enabled(not locked or key == cur)
        q, fps = self.s["quality"], int(self.s["fps"])
        note = (f"{oc.video_kbps(q, fps) / 1000:g} Mbps・1時間で約 "
                f"{oc.fmt_bytes(oc.recording_bytes(q, fps, 3600))}")
        if locked:
            note += "　（録画中は変更できません）"
        self.cfg_note.config(text=note)

    def _refresh_folder(self):
        f = self.s.get("save_folder") or ""
        self.folder_lbl.config(text=f or "（未選択：「変更…」で選んでください）",
                               fg=FG if f else ERR)
        self.fname_lbl.config(text="ファイル名: " + oc.filename_preview(self.title_var.get(),
                                                                       self.s["format"]))
        self._refresh_free()

    def _refresh_free(self):
        f = self.s.get("save_folder") or ""
        if not f:
            self.free_lbl.config(text="")
            return
        try:
            free = oc.free_bytes(f)
            self.free_cache = free
            per_hour = oc.recording_bytes(self.s["quality"], int(self.s["fps"]), 3600)
            self.free_lbl.config(text=f"空き容量 {oc.fmt_bytes(free)}（{oc.disk_label(f)}・"
                                      f"今の設定で約 {free / per_hour:.1f} 時間分）", fg=SUB)
        except Exception as e:
            self.free_lbl.config(text=f"空き容量を確認できません: {e}", fg=ERR)

    def _limit_minutes(self):
        try:
            h = int(self.h_var.get() or 0)
            m = int(self.m_var.get() or 0)
            return max(1, h * 60 + m)
        except ValueError:
            return int(self.s["stop_after_minutes"])

    def _refresh_limit(self):
        on = bool(self.s["stop_after_enabled"])
        self.btn_stop_after.config(text="ON" if on else "OFF")
        self.btn_stop_after.set_colors(*(BTN_SELECTED, BTN_SELECTED_HOVER) if on else (BTN, BTN_HOVER))
        mins = int(self.s["stop_after_minutes"])
        if self.rec and self.rec.get("stop_at"):
            stop_at = self.rec["stop_at"]
            left = (stop_at - datetime.now()).total_seconds()
            why = "（予約の終了時刻）" if self.rec.get("mode") == "schedule" else ""
            self.limit_lbl.config(text=f"停止予定 {stop_at:%H:%M}{why}　残り {oc.fmt_duration(left)}",
                                  fg=WARN)
        elif on:
            self.limit_lbl.config(text=f"録画開始から {mins // 60}時間{mins % 60:02d}分 で自動停止します",
                                  fg=SUB)
        else:
            self.limit_lbl.config(text="OFF：停止ボタンを押すまで録画（予約は終了時刻で停止）",
                                  fg=SUB)

    def _refresh_schedule(self):
        if self.schedule:
            txt = "予約中: " + su.fmt_window(self.schedule["start"], self.schedule["end"])
            if self.schedule.get("running"):
                txt = "予約録画中: " + su.fmt_window(self.schedule["start"], self.schedule["end"])
            txt += f"\n保存先: {self.schedule['save_folder']}"
            self.sched_lbl.config(text=txt, fg=WARN)
            self.btn_unsched.set_enabled(True)
        else:
            self.sched_lbl.config(text="予約なし（例 21:00。過ぎた時刻は翌日になります）", fg=SUB)
            self.btn_unsched.set_enabled(False)

    def _refresh_detect(self):
        if self.detector:
            self.btn_detect.config(text="待機をやめる")
            self.btn_detect.set_colors(BTN_SELECTED, BTN_SELECTED_HOVER)
        else:
            self.btn_detect.config(text="待機を始める")
            self.btn_detect.set_colors(BTN, BTN_HOVER)
            if not self.detect_lbl.cget("text"):
                self.detect_lbl.config(text="映画の始まりを映像と音で判定して録画します。"
                                            "終わりは判定しません（時間指定で終了と併用）。")

    def _refresh_shutdown(self):
        on = bool(self.s["shutdown_after"])
        self.btn_shutdown.config(text="終了後に電源オフ： ON" if on else "終了後に電源オフ： OFF")
        self.btn_shutdown.set_colors(*(REC, REC_HOVER) if on else (BTN, BTN_HOVER))

    def _refresh_perm(self):
        def mark(v):
            return "✅" if v is True else "⚠️"
        self.perm_lbl.config(text=f"許可の状態　映像・音声 {mark(self.s.get('perm_av_ok'))}　"
                                  f"電源オフ {mark(self.s.get('perm_shutdown_ok'))}"
                                  + ("" if self.s.get("perm_av_ok") is True and
                                     self.s.get("perm_shutdown_ok") is True
                                     else "　→「初回チェック」を押してください"))

    def _refresh_rec(self):
        recording = self.rec is not None
        self.btn_rec.set_enabled(not recording and not self.rec_busy)
        self.btn_stop.set_enabled(recording and not self.rec_busy)
        if recording:
            self.lamp.config(fg=REC)
            self.rec_state_lbl.config(text="録画中", fg=ERR)
            mode = {"record": "手動", "schedule": "予約", "detect": "自動検知"}[self.rec["mode"]]
            self.rec_info_lbl.config(text=f"{mode}で開始 {self.rec['started']:%H:%M}　"
                                          f"{oc.describe_short(self.rec['quality'], self.rec['fps'], self.rec['format'])}\n"
                                          f"保存先: {self.rec['save_folder']}")
        else:
            self.lamp.config(fg=SUB)
            self.rec_state_lbl.config(text="準備中…" if self.rec_busy else "停止中", fg=FG)
            if not self.rec_busy:
                self.clock_lbl.config(text="0:00:00")
            self.rec_info_lbl.config(text=self.saved_info)
        self._refresh_choices()
        self._refresh_limit()

    # ================================================================ banners

    def set_banner(self, key, text=None, level="error"):
        if text is None:
            self.banners.pop(key, None)
        else:
            self.banners[key] = (text, level)
        for w in self.banner_frame.winfo_children():
            w.destroy()
        for k, (t, lv) in self.banners.items():
            bg, fg = (ERR_BG, ERR) if lv == "error" else (WARN_BG, WARN)
            tk.Label(self.banner_frame, text=t, bg=bg, fg=fg, font=FONT, anchor="w",
                     justify="left", wraplength=1020, padx=12, pady=4).pack(fill="x", pady=(0, 4))

    # ================================================================ events from threads

    def ev_log(self, p):
        line, level = p
        self.log_box.configure(state="normal")
        self.log_box.insert("end", line + "\n", level if level in ("warn", "error") else ())
        lines = int(self.log_box.index("end-1c").split(".")[0])
        if lines > 800:
            self.log_box.delete("1.0", f"{lines - 800}.0")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def ev_call(self, p):
        fn, res = p
        if fn:
            fn(res)

    def ev_error(self, p):
        exc, context, on_err = p
        self.log(f"エラー: {context} {type(exc).__name__}: {exc}", "error")
        if on_err:
            on_err(exc)
        show_exception(self.root, exc, context)

    def ev_conn_state(self, p):
        state, detail = p
        if state == "connected":
            self.conn_lbl.config(text="● OBS 接続中", fg=OK)
            self.set_banner("conn")
            self.apply_folder_to_obs(quiet=True)
        elif state == "connecting":
            self.conn_lbl.config(text="● OBS に接続しています…", fg=WARN)
        elif state == "obs_closed":
            self.conn_lbl.config(text="● OBS が終了しています", fg=ERR)
            self.set_banner("conn", "OBS が終了しました（落ちた可能性があります）。自動で再起動して接続し直します。")
        else:
            self.conn_lbl.config(text="● OBS と切断", fg=ERR)
            self.set_banner("conn", "OBS との接続が切れました。自動で接続し直しています。")

    def ev_conn_failed(self, e):
        self.log(f"OBS に接続できません: {e}", "error")
        self.set_banner("conn", f"OBS に接続できません。自動で再試行しています。\n{e}")

    def ev_conn_lost(self, p):
        self.log(f"OBS との接続が切れました: {p['error']}", "error")
        if self.rec is not None:
            self.set_banner("rec_lost", "録画中に OBS との接続が切れました。録画は止まっている可能性があります。"
                                        "保存先のファイルを確認してください。")
            self.log("録画中に接続が切れたため、録画を終了扱いにします", "error")
            self.rec = None
            if self.schedule and self.schedule.get("running"):
                self._clear_schedule("予約録画中に OBS との接続が切れました")
            self._refresh_rec()
            self._update_keep_awake()

    def ev_sources_ok(self, info):
        self.set_banner("elgato")
        self.log(f"Elgato を登録しました（映像: {info.get('video_device')} / 音声: {info.get('audio_device')}）")

    def ev_sources_failed(self, e):
        msg = str(e) if type(e).__name__ == "OBSRecordError" else f"{type(e).__name__}: {e}"
        self.set_banner("elgato", "Elgato 4K S が見つかりません。USB の接続と、ほかのアプリが使っていないかを確認してください。")
        self.log("Elgato の登録に失敗: " + msg, "error")

    def ev_rec_status(self, p):
        if p["active"]:
            self.clock_lbl.config(text=oc.fmt_duration(p["duration_ms"] / 1000))
            if self.rec is None and not self.rec_busy:
                # recording running that we did not start in this session (e.g. app restarted)
                self.rec = {"mode": "record", "started": datetime.now() - timedelta(
                    milliseconds=p["duration_ms"]), "quality": self.s["quality"],
                    "fps": int(self.s["fps"]), "format": self.s["format"],
                    "save_folder": self.s.get("save_folder", ""), "stop_at": None}
                self.log("OBS が録画中だったため、録画中として表示します", "warn")
                self._refresh_rec()
                self._update_keep_awake()

    def ev_rec_file(self, path):
        self.last_rec_file = path
        if self.rec is not None and not self.rec_busy:
            # OBS stopped on its own
            self.log(f"OBS が録画を停止しました: {path}", "warn")
            self._finish_recording(path, unexpected=True)

    def ev_rec_stopped(self, p):
        expected = bool(p and p.get("expected"))

        def later():
            # normally the stop request (or the RecordStateChanged event) has already
            # finished the recording; this only catches the cases where neither did
            if self.rec is not None and not self.rec_busy:
                if expected:
                    self.log("OBS の録画は止まっています。録画を終了として扱います", "warn")
                    self._finish_recording(self.last_rec_file)
                else:
                    self.log("録画が予期せず停止しました", "error")
                    self._finish_recording(self.last_rec_file, unexpected=True)
        self.root.after(3000, later)

    def ev_detect_status(self, text):
        if self.detector:
            left = self.detector.remaining()
            self.detect_lbl.config(text=f"{text}\n待機の残り {oc.fmt_duration(left)}", fg=WARN)

    def ev_detect_trigger(self, _):
        if not self.detector:
            return
        self.log("映画の開始を検知しました。録画を開始します", "warn")
        params = self.detect_params
        self._stop_detector("映画の開始を検知して録画を開始しました")
        stop_at = None
        if self.s["stop_after_enabled"]:
            stop_at = datetime.now() + timedelta(minutes=int(self.s["stop_after_minutes"]))
        self._start_recording("detect", params, stop_at)

    def ev_detect_timeout(self, _):
        mins = self.s["detect_wait_limit_minutes"]
        self._stop_detector(f"{mins} 分たっても映画が始まらなかったため、待機をやめました")
        self.log(f"自動検知: 待機の上限（{mins} 分）に達したので待機をやめました", "warn")

    def ev_detect_problem(self, e):
        self.log(f"自動検知: 映像を取得できない状態が続いています: {e}", "error")

    # ================================================================ settings handlers

    def save(self, **kw):
        self.s.update(kw)
        oc.save_settings(self.s)

    def set_quality(self, k):
        if self.rec is None:
            self.save(quality=k)
            self._refresh_choices()
            self._refresh_free()

    def set_fps(self, k):
        if self.rec is None:
            self.save(fps=int(k))
            self._refresh_choices()
            self._refresh_free()

    def set_format(self, k):
        if self.rec is None:
            self.save(format=k)
            self._refresh_choices()
            self._refresh_folder()

    def choose_folder(self):
        cur = self.s.get("save_folder") or str(Path.home() / "Movies")
        path = filedialog.askdirectory(parent=self.root, initialdir=cur,
                                       title="録画の保存先フォルダを選んでください")
        if path:
            self.set_save_folder(path)

    def open_settings(self):
        SettingsDialog(self.root, self)

    def set_save_folder(self, path):
        """Remember the folder and point OBS's recording folder at it straight away."""
        self.save(save_folder=path)
        self._refresh_folder()
        self.log(f"保存先を変更しました: {path}（{oc.disk_label(path)}）")
        self.apply_folder_to_obs()

    def apply_folder_to_obs(self, quiet=False):
        """Runs in the background; problems go to the log only (no pop-up)."""
        folder = self.s.get("save_folder") or ""
        if not folder or self.ctrl.state != "connected":
            return

        def work():
            try:
                res = self.ctrl.apply_record_directory(folder)
            except Exception as e:
                self.log(f"OBS の保存先に反映できませんでした（録画開始時にもう一度反映します）: {e}", "warn")
                return
            if res == "recording":
                self.log("録画中のため、OBS の保存先は次の録画から変わります", "warn")
            elif not quiet:
                self.log(f"OBS の保存先に反映しました: {folder}")
        threading.Thread(target=work, daemon=True).start()

    def _title_changed(self):
        self.save(title=self.title_var.get())
        self.fname_lbl.config(text="ファイル名: " + oc.filename_preview(self.title_var.get(),
                                                                       self.s["format"]))

    def _limit_changed(self):
        mins = self._limit_minutes()
        if mins != self.s["stop_after_minutes"]:
            self.save(stop_after_minutes=mins)
            self._apply_limit_to_current()
        self._refresh_limit()

    def toggle_stop_after(self):
        self.save(stop_after_enabled=not self.s["stop_after_enabled"])
        self._apply_limit_to_current()
        self._refresh_limit()

    def quick_stop(self, mins):
        self.h_var.set(str(mins // 60))
        self.m_var.set(str(mins % 60))
        self.save(stop_after_minutes=mins, stop_after_enabled=True)
        self._apply_limit_to_current()
        self._refresh_limit()

    def _apply_limit_to_current(self):
        """Changing the time limit during a manual / auto recording updates its stop time."""
        if not self.rec or self.rec["mode"] == "schedule":
            return
        if self.s["stop_after_enabled"]:
            stop_at = self.rec["started"] + timedelta(minutes=int(self.s["stop_after_minutes"]))
            self.rec["stop_at"] = stop_at
            if stop_at <= datetime.now():
                if messagebox.askyesno("確認", "停止予定の時刻をすでに過ぎています。今すぐ録画を停止しますか？",
                                       parent=self.root):
                    self.stop_recording("時間指定で終了")
                else:
                    self.rec["stop_at"] = None
                    self.save(stop_after_enabled=False)
        else:
            self.rec["stop_at"] = None

    def _wait_changed(self):
        try:
            v = max(1, int(self.wait_var.get()))
        except ValueError:
            return
        self.save(detect_wait_limit_minutes=v)
        if self.detector:
            self.detector.wait_limit_sec = v * 60

    def toggle_shutdown(self):
        if not self.s["shutdown_after"] and self.s.get("perm_shutdown_ok") is not True:
            if not messagebox.askyesno(
                    "電源オフの許可が未確認です",
                    "電源オフの許可がまだ確認できていません。\n"
                    "このままだと、録画終了後に macOS の確認画面が出て止まり、電源が切れないことがあります。\n\n"
                    "先に「初回チェック」を押すことをおすすめします。\nこのまま ON にしますか？",
                    parent=self.root, icon="warning"):
                return
        self.save(shutdown_after=not self.s["shutdown_after"])
        self._refresh_shutdown()
        self.log("終了後に電源オフ: " + ("ON" if self.s["shutdown_after"] else "OFF"))

    def copy_log(self):
        from ui_kit import copy_to_clipboard
        text = self.log_box.get("1.0", "end")
        ok = copy_to_clipboard(text)
        self.log("ログをコピーしました" if ok else "ログのコピーに失敗しました")

    # ================================================================ recording

    def _planned_seconds(self):
        if self.s["stop_after_enabled"]:
            mins = int(self.s["stop_after_minutes"])
            return mins * 60, f"（時間指定 {mins // 60}時間{mins % 60:02d}分）"
        return oc.DEFAULT_RECORD_SECONDS_NO_LIMIT, "（終了時刻の指定が無いため 3 時間で計算）"

    def on_record_button(self):
        if self.rec is not None or self.rec_busy:
            self.log("すでに録画中です（二重には開始しません）", "warn")
            return
        if self.ctrl.state != "connected":
            messagebox.showwarning("OBS 未接続", "OBS にまだ接続されていません。上の表示が「OBS 接続中」になってから押してください。",
                                   parent=self.root)
            return
        if not self.s.get("save_folder"):
            messagebox.showwarning("保存先が未選択",
                                   "保存先がまだ選ばれていません。次の画面で保存先を選んでください。",
                                   parent=self.root)
        secs, note = self._planned_seconds()
        SaveConfirmDialog(self.root, "record", self.s, secs, note, self._confirmed_manual)

    def _confirmed_manual(self, res):
        if not res["save_folder"]:
            return
        self._store_params(res)
        if res["low_space_override"]:
            self.log("空き容量が足りない状態で録画を開始します", "warn")
        stop_at = None
        if self.s["stop_after_enabled"]:
            stop_at = datetime.now() + timedelta(minutes=int(self.s["stop_after_minutes"]))
        self._start_recording("record", res, stop_at)

    def _store_params(self, res):
        self.save(save_folder=res["save_folder"], title=res["title"], quality=res["quality"],
                  fps=int(res["fps"]), format=res["format"])
        if self.title_var.get() != res["title"]:
            self.title_var.set(res["title"])
        self.refresh_all()

    def _start_recording(self, mode, params, stop_at):
        if self.rec is not None or self.rec_busy:
            self.log("すでに録画中のため開始しませんでした", "warn")
            return
        self.rec_busy = True
        self._stop_detector(None)
        self._refresh_rec()
        p = dict(params)

        def work():
            self.ctrl.start_recording(p["quality"], int(p["fps"]), p["format"],
                                      p["save_folder"], p.get("title", ""))
            return True

        def ok(_):
            self.rec_busy = False
            self.rec = {"mode": mode, "started": datetime.now(), "quality": p["quality"],
                        "fps": int(p["fps"]), "format": p["format"],
                        "save_folder": p["save_folder"], "stop_at": stop_at}
            self.set_banner("rec_lost")
            self.set_banner("disk")
            self._refresh_rec()
            self._update_keep_awake()

        def err(_e):
            self.rec_busy = False
            if mode == "schedule":
                self._clear_schedule("予約録画を開始できませんでした")
            self._refresh_rec()
            self._update_keep_awake()

        self.run_bg(work, ok, "録画を開始できませんでした。", err)

    def on_stop_button(self):
        if self.rec is None or self.rec_busy:
            return
        self.stop_recording("停止ボタン")

    def stop_recording(self, reason):
        if self.rec is None or self.rec_busy:
            return
        self.rec_busy = True
        self._refresh_rec()
        self.log(f"録画を停止します（{reason}）")

        def ok(path):
            self.rec_busy = False
            self._finish_recording(path or self.last_rec_file)

        def err(_e):
            self.rec_busy = False
            if not self.ctrl.recording:
                # the request failed but OBS did stop: treat the recording as finished
                self._finish_recording(self.last_rec_file)
            else:
                self._refresh_rec()

        self.run_bg(self.ctrl.stop_recording, ok, "録画を停止できませんでした。", err)

    def _finish_recording(self, path, unexpected=False):
        rec, self.rec = self.rec, None
        if rec is None:
            return
        # 録画名 belongs to this recording; the next one starts with an empty field
        self.title_var.set("")
        self.saved_info = "保存しています…"
        self._refresh_rec()
        if self.schedule and self.schedule.get("running"):
            self._clear_schedule("予約録画が終わりました")
        if unexpected:
            self.set_banner("rec_lost", "録画が途中で止まりました（空き容量不足や OBS のエラーの可能性）。ログを確認してください。")
        self.log(f"録画ファイル: {path}")
        if path and rec["format"] == "mkv_mp4" and str(path).lower().endswith(".mkv"):
            self.saved_info = "MP4 に変換しています…"
            self._refresh_rec()
            self.log("MP4 への変換が終わるのを待っています…")
            self.run_bg(lambda: self.ctrl.wait_for_remux(path),
                        lambda mp4: self._after_saved(mp4, True), "MP4 変換の確認でエラー")
        else:
            self._after_saved(path, False)

    def _after_saved(self, final_path, was_remux):
        if final_path:
            self.saved_info = f"保存しました: {Path(final_path).name}\n（場所: {Path(final_path).parent}）"
        else:
            self.saved_info = "保存を確認できませんでした（ログを確認してください）"
        self._refresh_rec()
        if was_remux:
            if final_path:
                self.log(f"MP4 への変換が終わりました: {final_path}")
            else:
                self.log("MP4 への変換を確認できませんでした（MKV ファイルは残っています）", "error")
        self._update_keep_awake()
        if self.s["shutdown_after"]:
            if final_path:
                self.log("60 秒後に電源を切ります（キャンセルできます）", "warn")
                CountdownDialog(self.root, 60, self._do_shutdown,
                                lambda: self.log("電源オフをキャンセルしました", "warn"))
            else:
                self.log("ファイルの保存を確認できなかったため、電源オフは中止しました", "error")

    def _do_shutdown(self):
        self.log("Mac の電源を切ります", "warn")

        def work():
            self.ctrl.prepare_for_mac_shutdown()
            import subprocess
            r = subprocess.run(["osascript", "-e", 'tell application "System Events" to shut down'],
                               capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                raise oc.OBSRecordError("電源を切れませんでした。\n" + (r.stderr or "").strip() +
                                        "\n（ほかのアプリに保存していない書類があると止まることがあります）")
            return True

        self.run_bg(work, None, "電源オフに失敗しました。")

    # ================================================================ preview

    def open_preview(self):
        self.run_bg(self.ctrl.open_projector, lambda _: self.log("プレビューの窓を開きました"),
                    "プレビューを開けませんでした。")

    def close_preview(self):
        def done(ok):
            if not ok:
                messagebox.showinfo(
                    "プレビューを閉じる",
                    "プレビューの窓を自動で閉じられませんでした。\n"
                    "窓の左上の赤いボタンで閉じてください。\n\n"
                    "（自動で閉じるには、システム設定 →「プライバシーとセキュリティ」→"
                    "「アクセシビリティ」で OBS Record を許可してください）",
                    parent=self.root)
        self.run_bg(self.ctrl.close_projector, done, "プレビューを閉じられませんでした。")

    # ================================================================ schedule

    def set_schedule(self):
        try:
            start, end = su.compute_window(self.sched_start.get(), self.sched_end.get())
        except ValueError as e:
            messagebox.showwarning("時刻の入力", str(e), parent=self.root)
            return
        if not self._perm_warning_for_unattended():
            return
        secs = (end - start).total_seconds()
        SaveConfirmDialog(self.root, "schedule", self.s, secs, "（予約の開始〜終了）",
                          lambda res: self._confirmed_schedule(res, start, end),
                          extra_line="予約: " + su.fmt_window(start, end))

    def _perm_warning_for_unattended(self):
        missing = []
        if self.s.get("perm_av_ok") is not True:
            missing.append("映像・音声")
        if self.s["shutdown_after"] and self.s.get("perm_shutdown_ok") is not True:
            missing.append("電源オフ")
        if not missing:
            return True
        return messagebox.askyesno(
            "許可が未確認です",
            f"{'・'.join(missing)}の許可がまだ確認できていません。\n"
            "このままだと、予約の時刻に macOS の確認画面が出て止まることがあります。\n\n"
            "先に「初回チェック」を押すことをおすすめします。\nこのまま予約しますか？",
            parent=self.root, icon="warning")

    def _confirmed_schedule(self, res, start, end):
        if not res["save_folder"]:
            return
        self._store_params(res)
        self.schedule = {"start": start, "end": end, "save_folder": res["save_folder"],
                         "title": res["title"], "quality": res["quality"], "fps": int(res["fps"]),
                         "format": res["format"], "running": False}
        self._persist_schedule()
        self.log("予約しました: " + su.fmt_window(start, end))
        if res["low_space_override"]:
            self.log("空き容量が足りない状態で予約しました", "warn")
        self._refresh_schedule()
        self._update_keep_awake()

    def cancel_schedule(self):
        if not self.schedule:
            return
        if self.schedule.get("running"):
            if not messagebox.askyesno("確認", "予約録画の最中です。録画を停止して予約を取り消しますか？",
                                       parent=self.root):
                return
            self.stop_recording("予約の取り消し")
        self._clear_schedule("予約を取り消しました")

    def _clear_schedule(self, msg):
        self.schedule = None
        self._persist_schedule()
        self.log(msg)
        self._refresh_schedule()
        self._update_keep_awake()

    def _persist_schedule(self):
        if self.schedule:
            d = dict(self.schedule)
            d["start"] = d["start"].isoformat()
            d["end"] = d["end"].isoformat()
            d["running"] = False
            self.save(schedule=d)
        else:
            self.save(schedule=None)

    def _restore_schedule(self):
        d = self.s.get("schedule")
        if not d:
            return
        try:
            start = datetime.fromisoformat(d["start"])
            end = datetime.fromisoformat(d["end"])
        except Exception:
            self.save(schedule=None)
            return
        if end <= datetime.now():
            self.save(schedule=None)
            self.log("前回の予約は終了時刻を過ぎていたため取り消しました", "warn")
            return
        self.schedule = dict(d, start=start, end=end, running=False)
        self.sched_start.set(f"{start:%H:%M}")
        self.sched_end.set(f"{end:%H:%M}")
        self.log("前回の予約を復元しました: " + su.fmt_window(start, end))

    def _schedule_tick(self):
        sc = self.schedule
        if not sc or sc.get("running"):
            return
        now = datetime.now()
        if now >= sc["end"]:
            self._clear_schedule("予約の時間帯が終わっていたため、予約を取り消しました")
            return
        if now < sc["start"]:
            return
        if self.rec is not None or self.rec_busy:
            if not sc.get("busy_logged"):
                self.log("予約の開始時刻ですが、すでに録画中のため予約の録画は始めません", "warn")
                sc["busy_logged"] = True
            return
        if self.ctrl.state != "connected":
            if not sc.get("wait_logged"):
                self.log("予約の開始時刻ですが OBS に接続できていません。接続を待っています", "error")
                sc["wait_logged"] = True
            return
        # second capacity check, right before starting (plan ch.7)
        secs = (sc["end"] - now).total_seconds()
        try:
            need = oc.required_bytes(sc["quality"], sc["fps"], sc["format"], secs)
            free = oc.free_bytes(sc["save_folder"])
            if free < need:
                msg = (f"予約録画の開始直前の確認: 空き容量が足りません（必要 {oc.fmt_bytes(need)} / "
                       f"空き {oc.fmt_bytes(free)}）。録画は開始しますが、途中で止まる可能性があります。")
                self.log(msg, "error")
                self.set_banner("disk", msg)
        except Exception as e:
            self.log(f"予約録画の開始直前の容量確認に失敗: {e}", "error")
            self.set_banner("disk", f"保存先を確認できません: {sc['save_folder']}（{e}）")
        sc["running"] = True
        self.log("予約録画を開始します")
        self._refresh_schedule()
        self._start_recording("schedule", sc, sc["end"])

    # ================================================================ detection

    def toggle_detect(self):
        if self.detector:
            self._stop_detector("待機をやめました")
            return
        if self.rec is not None or self.rec_busy:
            messagebox.showinfo("自動録画", "録画中は待機を始められません。", parent=self.root)
            return
        if self.ctrl.state != "connected":
            messagebox.showwarning("OBS 未接続", "OBS にまだ接続されていません。", parent=self.root)
            return
        secs, note = self._planned_seconds()
        SaveConfirmDialog(self.root, "detect", self.s, secs, note, self._confirmed_detect)

    def _confirmed_detect(self, res):
        if not res["save_folder"]:
            return
        self._store_params(res)
        self.detect_params = res
        wait = int(self.s["detect_wait_limit_minutes"]) * 60
        self.detector = DetectorThread(self.ctrl, self.s["detector"], wait, self.post)
        self.detector.start()
        self.log(f"自動録画の待機を始めました（上限 {self.s['detect_wait_limit_minutes']} 分）")
        if not self.s["stop_after_enabled"]:
            self.log("時間指定で終了が OFF です。映画の終わりは自動で判定しないので、停止ボタンで止めてください", "warn")
        self.detect_lbl.config(text="準備中…", fg=WARN)
        self._refresh_detect()
        self._update_keep_awake()

    def _stop_detector(self, msg):
        if self.detector:
            self.detector.stop()
            self.detector = None
            if msg:
                self.detect_lbl.config(text=msg, fg=SUB)
                self.log(msg)
        self._refresh_detect()
        self._update_keep_awake()

    # ================================================================ first-run check (F12)

    def first_run_check(self):
        if self.ctrl.state != "connected":
            messagebox.showwarning("OBS 未接続", "OBS に接続されてから押してください。", parent=self.root)
            return
        messagebox.showinfo(
            "初回チェック",
            "これから macOS の許可の確認画面が出ることがあります。\n"
            "・「OBS がカメラ（マイク）へのアクセスを求めています」→「許可」\n"
            "・「OBS Record が System Events を制御しようとしています」→「OK」\n\n"
            "電源は切れません（許可の確認だけです）。",
            parent=self.root)
        self.log("初回チェックを始めます")

        def work():
            sd_ok, sd_msg = permissions.check_shutdown_permission()
            v_ok, a_ok, av_msg = permissions.check_av(self.ctrl, log=self.log)
            return sd_ok, sd_msg, v_ok, a_ok, av_msg

        def done(res):
            sd_ok, sd_msg, v_ok, a_ok, av_msg = res
            self.save(perm_shutdown_ok=sd_ok, perm_av_ok=bool(v_ok and a_ok))
            self._refresh_perm()
            text = ("初回チェックの結果\n\n" + ("✅ " if sd_ok else "⚠️ ") + sd_msg + "\n\n" + av_msg +
                    "\n\n※映像・音声は Super Box で何か再生している時に確認してください。")
            self.log(text.replace("\n\n", " / ").replace("\n", " / "),
                     "info" if sd_ok and v_ok and a_ok else "warn")
            messagebox.showinfo("初回チェックの結果", text, parent=self.root)
            if not sd_ok:
                permissions.open_privacy("automation")
            elif not v_ok:
                if messagebox.askyesno("カメラの許可", "映像が届いていません。カメラの許可の設定画面を開きますか？",
                                       parent=self.root):
                    permissions.open_privacy("camera")
            elif not a_ok:
                if messagebox.askyesno("マイクの許可", "音が届いていません。マイクの許可の設定画面を開きますか？",
                                       parent=self.root):
                    permissions.open_privacy("microphone")

        self.run_bg(work, done, "初回チェックでエラーが発生しました。")

    # ================================================================ timers

    def _tick(self):
        if self.closing:
            return
        self.tick_count += 1
        try:
            self._schedule_tick()
            if self.rec and self.rec.get("stop_at") and not self.rec_busy:
                if datetime.now() >= self.rec["stop_at"]:
                    self.stop_recording("予約の終了時刻" if self.rec["mode"] == "schedule"
                                        else "時間指定で終了")
            if self.rec:
                self._refresh_limit()
                if self.tick_count % 60 == 0:
                    self._disk_watch()
            if self.tick_count % 30 == 0:
                self._refresh_free()
        finally:
            self.root.after(1000, self._tick)

    def _disk_watch(self):
        """Plan ch.7: every minute while recording."""
        rec = self.rec
        folder = rec["save_folder"]
        if not Path(folder).exists():
            self.set_banner("disk", f"保存先が見つかりません（外付けディスクが外れた可能性）: {folder}")
            self.log(f"保存先が見つかりません: {folder}", "error")
            return
        free = oc.free_bytes(folder)
        one_min = oc.recording_bytes(rec["quality"], rec["fps"], 60)
        ten_min = one_min * 10
        if free < max(one_min * 2, 500e6):
            self.log(f"空き容量がほぼ無くなったため録画を停止します（空き {oc.fmt_bytes(free)}）", "error")
            self.set_banner("disk", "空き容量がほぼ無くなったため、ファイルが壊れないよう録画を自動停止しました。")
            self.stop_recording("空き容量不足")
        elif free < ten_min:
            msg = f"空き容量が少なくなっています（残り約 {free / one_min:.0f} 分ぶん / {oc.fmt_bytes(free)}）"
            self.set_banner("disk", msg, "warn")
            self.log(msg, "warn")
        else:
            self.set_banner("disk")

    def _meter_tick(self):
        if self.closing:
            return
        db = self.ctrl.audio_level()
        self.meter.delete("all")
        if db is None:
            self.meter_lbl.config(text="—")
        else:
            frac = min(1.0, max(0.0, (db + 60) / 60))
            w = int(self.meter_w * frac)
            color = OK if db < -12 else (WARN if db < -3 else ERR)
            self.meter.create_rectangle(0, 0, w, 14, fill=color, width=0)
            self.meter_lbl.config(text=f"{db:5.0f} dB" if db > -100 else "無音")
        self.root.after(250, self._meter_tick)

    def _update_keep_awake(self):
        need = self.rec is not None or self.rec_busy or self.schedule is not None or \
            self.detector is not None
        if need and not self.keep_awake.is_active:
            self.keep_awake.start()
            self.log("スリープ防止: ON")
        elif not need and self.keep_awake.is_active:
            self.keep_awake.stop()
            self.log("スリープ防止: OFF")

    # ================================================================ close

    def on_close(self):
        if self.rec is not None:
            if not messagebox.askyesno("録画中です", "録画中です。録画を停止してアプリを閉じますか？",
                                       parent=self.root):
                return
            try:
                self.ctrl.stop_recording()
            except Exception as e:
                self.log(f"停止に失敗: {e}", "error")
        elif self.schedule:
            if not messagebox.askyesno("予約があります",
                                       "アプリを閉じると予約録画は実行されません（次に起動した時に予約は復元されます）。\n閉じますか？",
                                       parent=self.root):
                return
        self.closing = True
        if self.detector:
            self.detector.stop()
        self.keep_awake.stop()
        self.log("アプリを終了します")
        try:
            self.ctrl.close(quit_obs=True)
        except Exception:
            pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def main():
    try:
        App().run()
    except Exception as e:
        # startup failure: show the error in a window with a copy button
        tb = traceback.format_exc()
        print(tb, file=sys.stderr)
        try:
            root = tk.Tk()
            root.withdraw()
            d = ErrorDialog(root, f"OBS Record を起動できませんでした: {type(e).__name__}: {e}", tb)
            d.protocol("WM_DELETE_WINDOW", root.destroy)
            d.wait_window()
            root.destroy()
        except Exception:
            sys.exit(1)       # the launcher shows its own dialog
        sys.exit(3)           # 3 = error already shown to the user


if __name__ == "__main__":
    main()
