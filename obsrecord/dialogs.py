#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dialogs.py — OBS Record dialogs

  SaveConfirmDialog  plan ch.7: save folder / title / required vs free space,
                     warning with "保存先を変える" / "画質を下げる" / "このまま録画する"
  CountdownDialog    plan ch.6: 60-second shutdown countdown with cancel
"""

import tkinter as tk
from tkinter import filedialog
from pathlib import Path

import obs_common as oc
from ui_kit import (BG, PANEL, PANEL2, FG, SUB, OK, ERR, ERR_BG, WARN, BTN, BTN_HOVER,
                    REC, REC_HOVER, GREEN, GREEN_HOVER, FONT, FONT_SMALL, FONT_BOLD,
                    FONT_BIG, LabelButton)

MODES = {
    # mode: (window title, OK button, "continue anyway" button)
    "record":   ("録画の保存先の確認", "この場所に保存して録画開始", "このまま録画する"),
    "schedule": ("予約録画の保存先の確認", "この内容で予約する", "このまま予約する"),
    "detect":   ("自動録画の保存先の確認", "この内容で待機を始める", "このまま待機を始める"),
}


class SaveConfirmDialog(tk.Toplevel):
    def __init__(self, master, mode, settings: dict, seconds: float, seconds_note: str,
                 on_ok, extra_line: str = ""):
        super().__init__(master)
        self.mode = mode
        self.on_ok = on_ok
        self.seconds = seconds
        self.folder = settings.get("save_folder") or ""
        self.quality = settings["quality"]
        self.fps = int(settings["fps"])
        self.fmt = settings["format"]
        title_txt, ok_txt, anyway_txt = MODES[mode]

        self.title(title_txt)
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(master)

        pad = {"padx": 20}
        tk.Label(self, text=title_txt, bg=BG, fg=FG, font=FONT_BOLD, anchor="w").pack(
            fill="x", pady=(16, 4), **pad)
        if extra_line:
            tk.Label(self, text=extra_line, bg=BG, fg=SUB, font=FONT_SMALL, anchor="w").pack(
                fill="x", **pad)

        box = tk.Frame(self, bg=PANEL)
        box.pack(fill="x", pady=8, **pad)
        box.columnconfigure(1, weight=1)

        def row(r, label):
            tk.Label(box, text=label, bg=PANEL, fg=SUB, font=FONT_SMALL, anchor="w").grid(
                row=r, column=0, sticky="nw", padx=(12, 8), pady=6)

        row(0, "保存先")
        self.folder_lbl = tk.Label(box, text="", bg=PANEL, fg=FG, font=FONT, anchor="w",
                                   justify="left", wraplength=460)
        self.folder_lbl.grid(row=0, column=1, sticky="w", pady=6)
        LabelButton(box, "変更…", self.choose_folder, font=FONT_SMALL, pady=4).grid(
            row=0, column=2, padx=10, pady=6)

        row(1, "タイトル（空欄可）")
        self.title_var = tk.StringVar(value=settings.get("title", ""))
        ent = tk.Entry(box, textvariable=self.title_var, font=FONT, bg=PANEL2, fg=FG,
                       insertbackground=FG, relief="flat", width=34)
        ent.grid(row=1, column=1, columnspan=2, sticky="we", padx=(0, 10), pady=6, ipady=4)
        self.title_var.trace_add("write", lambda *_: self.refresh())

        row(2, "ファイル名")
        self.name_lbl = tk.Label(box, text="", bg=PANEL, fg=FG, font=FONT, anchor="w")
        self.name_lbl.grid(row=2, column=1, columnspan=2, sticky="w", pady=6)

        row(3, "録画設定")
        self.q_lbl = tk.Label(box, text="", bg=PANEL, fg=FG, font=FONT, anchor="w")
        self.q_lbl.grid(row=3, column=1, columnspan=2, sticky="w", pady=6)

        row(4, "録画時間の見込み")
        tk.Label(box, text=f"{oc.fmt_duration(seconds)}　{seconds_note}", bg=PANEL, fg=FG,
                 font=FONT, anchor="w").grid(row=4, column=1, columnspan=2, sticky="w", pady=6)

        row(5, "必要な容量")
        self.need_lbl = tk.Label(box, text="", bg=PANEL, fg=FG, font=FONT, anchor="w",
                                 justify="left")
        self.need_lbl.grid(row=5, column=1, columnspan=2, sticky="w", pady=6)

        row(6, "空き容量")
        self.free_lbl = tk.Label(box, text="", bg=PANEL, fg=FG, font=FONT_BOLD, anchor="w")
        self.free_lbl.grid(row=6, column=1, columnspan=2, sticky="w", pady=(6, 12))

        # warning area
        self.warn = tk.Frame(self, bg=ERR_BG)
        self.warn_lbl = tk.Label(self.warn, text="", bg=ERR_BG, fg=ERR, font=FONT, anchor="w",
                                 justify="left", wraplength=620)
        self.warn_lbl.pack(fill="x", padx=12, pady=(10, 6))
        self.warn_btns = tk.Frame(self.warn, bg=ERR_BG)
        self.warn_btns.pack(fill="x", padx=12, pady=(0, 10))
        LabelButton(self.warn_btns, "保存先を変える", self.choose_folder).pack(side="left")
        LabelButton(self.warn_btns, "画質を下げる", self.toggle_lower).pack(side="left", padx=8)
        self.anyway_btn = LabelButton(self.warn_btns, anyway_txt, self.ok_anyway,
                                      bg=REC, hover=REC_HOVER)
        self.anyway_btn.pack(side="left")
        self.lower_box = tk.Frame(self.warn, bg=ERR_BG)

        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", side="bottom", pady=16, **pad)
        self.ok_btn = LabelButton(bar, ok_txt, self.ok, bg=GREEN, hover=GREEN_HOVER,
                                  font=FONT_BOLD, pady=12)
        self.ok_btn.pack(side="left")
        LabelButton(bar, "キャンセル", self.destroy).pack(side="right")
        self.bar = bar

        self.refresh()
        self.grab_set()
        ent.focus_set()
        self.update_idletasks()
        x = master.winfo_rootx() + max(0, (master.winfo_width() - self.winfo_width()) // 2)
        y = master.winfo_rooty() + 60
        self.geometry(f"+{x}+{y}")

    # ---- state
    def need(self, q=None, fps=None, fmt=None):
        return oc.required_bytes(q or self.quality, fps or self.fps, fmt or self.fmt,
                                 self.seconds)

    def refresh(self):
        self.folder_lbl.config(text=self.folder or "（未選択）", fg=FG if self.folder else ERR)
        self.name_lbl.config(text=oc.filename_preview(self.title_var.get(), self.fmt))
        self.q_lbl.config(text=oc.describe(self.quality, self.fps, self.fmt))
        need = self.need()
        note = "（録画分＋余裕1割" + ("＋MP4変換で一時的に約2倍" if self.fmt == "mkv_mp4" else "") + "）"
        self.need_lbl.config(text=f"{oc.fmt_bytes(need)}　{note}")

        problem = None
        if not self.folder:
            self.free_lbl.config(text="—", fg=SUB)
            problem = "folder"
            self.warn_lbl.config(text="保存先が選ばれていません。「変更…」で保存先を選んでください。")
        else:
            try:
                free = oc.free_bytes(self.folder)
                enough = free >= need
                self.free_lbl.config(text=f"{oc.fmt_bytes(free)}　" + ("十分です" if enough else "足りません"),
                                     fg=OK if enough else ERR)
                if not enough:
                    problem = "space"
                    self.warn_lbl.config(text=(
                        f"空き容量が足りません（必要 {oc.fmt_bytes(need)} / 空き {oc.fmt_bytes(free)}）。\n"
                        "保存先を変えるか、画質を下げてください。このまま続けると途中で止まることがあります。"))
            except Exception as e:
                problem = "folder"
                self.free_lbl.config(text="確認できません", fg=ERR)
                self.warn_lbl.config(text=f"保存先の空き容量を確認できません: {e}")

        if problem:
            self.warn.pack(fill="x", padx=20, pady=(0, 4), before=self.bar)
            for w in (self.warn_btns,):
                w.pack_configure()
            self.anyway_btn.set_enabled(problem == "space")
            self.ok_btn.set_enabled(False)
        else:
            self.warn.pack_forget()
            self.ok_btn.set_enabled(True)

    def choose_folder(self):
        initial = self.folder if self.folder and Path(self.folder).exists() else str(Path.home() / "Movies")
        path = filedialog.askdirectory(parent=self, initialdir=initial,
                                       title="録画の保存先フォルダを選んでください")
        if path:
            self.folder = path
            self.refresh()

    def toggle_lower(self):
        if self.lower_box.winfo_ismapped():
            self.lower_box.pack_forget()
            return
        for w in self.lower_box.winfo_children():
            w.destroy()
        cur = self.need()
        options = []
        for q in oc.QUALITY_ORDER:
            for fps in oc.FPS_CHOICES:
                n = self.need(q, fps, self.fmt)
                if n < cur:
                    options.append((n, q, fps))
        options.sort(reverse=True)
        free = oc.free_bytes(self.folder) if self.folder else 0
        if not options:
            tk.Label(self.lower_box, text="これ以上下げられる画質はありません。", bg=ERR_BG,
                     fg=FG, font=FONT_SMALL).pack(anchor="w")
        for n, q, fps in options:
            ok = n <= free
            LabelButton(self.lower_box,
                        f"{oc.describe(q, fps, self.fmt)}　必要 {oc.fmt_bytes(n)}" + ("　✅" if ok else "　⚠️ まだ足りない"),
                        lambda q=q, fps=fps: self.pick_quality(q, fps),
                        font=FONT_SMALL, pady=6, anchor="w").pack(fill="x", pady=2)
        self.lower_box.pack(fill="x", padx=12, pady=(0, 10))

    def pick_quality(self, q, fps):
        self.quality, self.fps = q, fps
        self.lower_box.pack_forget()
        self.refresh()

    def result(self, low_space):
        return {"save_folder": self.folder, "title": self.title_var.get().strip(),
                "quality": self.quality, "fps": self.fps, "format": self.fmt,
                "low_space_override": low_space}

    def ok(self):
        res = self.result(False)
        self.destroy()
        self.on_ok(res)

    def ok_anyway(self):
        res = self.result(True)
        self.destroy()
        self.on_ok(res)


class CountdownDialog(tk.Toplevel):
    """Shutdown countdown with a cancel button."""

    def __init__(self, master, seconds, on_finish, on_cancel, text="秒後に Mac の電源を切ります"):
        super().__init__(master)
        self.title("電源オフ")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.remaining = seconds
        self.on_finish, self.on_cancel = on_finish, on_cancel
        self.num = tk.Label(self, text=str(seconds), bg=BG, fg=WARN, font=("Menlo", 64, "bold"))
        self.num.pack(padx=60, pady=(24, 0))
        tk.Label(self, text=text, bg=BG, fg=FG, font=FONT_BOLD).pack(padx=40)
        tk.Label(self, text="録画ファイルの保存は完了しています。", bg=BG, fg=SUB,
                 font=FONT_SMALL).pack(pady=(6, 0))
        LabelButton(self, "キャンセル（電源を切らない）", self.cancel, bg=REC, hover=REC_HOVER,
                    font=FONT_BOLD, pady=14).pack(pady=24)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.update_idletasks()
        x = master.winfo_rootx() + max(0, (master.winfo_width() - self.winfo_reqwidth()) // 2)
        y = master.winfo_rooty() + max(0, (master.winfo_height() - self.winfo_reqheight()) // 3)
        self.geometry(f"+{x}+{y}")
        self.lift()
        self.attributes("-topmost", True)
        self._job = self.after(1000, self._tick)

    def _tick(self):
        self.remaining -= 1
        if self.remaining <= 0:
            self.destroy()
            self.on_finish()
            return
        self.num.config(text=str(self.remaining))
        self._job = self.after(1000, self._tick)

    def cancel(self):
        try:
            self.after_cancel(self._job)
        except Exception:
            pass
        self.destroy()
        self.on_cancel()
