#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
runner_window.py — OBS Record progress / error window (v0.2)

Runs a task in a background thread and shows its progress in a window.
If the task fails, the full error text is shown in red and can be copied
with the "エラーをコピー" button. "結果を全部コピー" copies the whole log.

Buttons are Label-based because tk.Button ignores colors under the macOS Aqua theme.
"""

import queue
import subprocess
import sys
import threading
import traceback
import tkinter as tk

BG = "#1e1e2e"
PANEL = "#2a2a3c"
FG = "#e6e6f0"
SUB = "#9a9ab0"
OK = "#8ae234"
ERR = "#ff6b6b"
ERR_BG = "#3a1e24"
BTN = "#3d3d55"
BTN_HOVER = "#55557a"
BTN_ACCENT = "#c0392b"
BTN_ACCENT_HOVER = "#e04a3a"

FONT = ("Hiragino Sans", 13)
FONT_BOLD = ("Hiragino Sans", 15, "bold")
MONO = ("Menlo", 12)


def copy_to_clipboard(text: str) -> bool:
    try:
        subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
        return True
    except Exception:
        return False


class LabelButton(tk.Label):
    def __init__(self, master, text, command, bg=BTN, hover=BTN_HOVER, **kw):
        super().__init__(master, text=text, bg=bg, fg="white", font=FONT,
                         padx=18, pady=8, cursor="hand2", **kw)
        self._bg, self._hover, self._command = bg, hover, command
        self._enabled = True
        self.bind("<Enter>", lambda e: self._enabled and self.config(bg=self._hover))
        self.bind("<Leave>", lambda e: self.config(bg=self._bg if self._enabled else PANEL))
        self.bind("<Button-1>", lambda e: self._enabled and self._command())

    def set_enabled(self, enabled: bool):
        self._enabled = enabled
        self.config(bg=self._bg if enabled else PANEL, fg="white" if enabled else SUB,
                    cursor="hand2" if enabled else "arrow")


class RunnerWindow:
    def __init__(self, title: str, task):
        """task(log) runs in a worker thread; raising an exception means failure."""
        self.task = task
        self.q = queue.Queue()
        self.lines = []
        self.error_text = ""
        self.running = True

        self.root = tk.Tk()
        self.root.title(title)
        self.root.configure(bg=BG)
        self.root.geometry("820x640")
        self.root.minsize(600, 420)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.status = tk.Label(self.root, text="実行中…", bg=BG, fg=FG, font=FONT_BOLD,
                               anchor="w")
        self.status.pack(fill="x", padx=16, pady=(14, 6))

        log_frame = tk.Frame(self.root, bg=PANEL)
        log_frame.pack(fill="both", expand=True, padx=16)
        self.log_box = tk.Text(log_frame, bg=PANEL, fg=FG, font=MONO, wrap="word",
                               relief="flat", padx=10, pady=8, height=14,
                               insertbackground=FG, highlightthickness=0)
        sb = tk.Scrollbar(log_frame, command=self.log_box.yview)
        self.log_box.configure(yscrollcommand=sb.set, state="disabled")
        sb.pack(side="right", fill="y")
        self.log_box.pack(side="left", fill="both", expand=True)

        # error area (hidden until an error happens)
        self.err_frame = tk.Frame(self.root, bg=ERR_BG)
        tk.Label(self.err_frame, text="❌ エラーの内容", bg=ERR_BG, fg=ERR, font=FONT_BOLD,
                 anchor="w").pack(fill="x", padx=10, pady=(8, 2))
        self.err_box = tk.Text(self.err_frame, bg=ERR_BG, fg=ERR, font=MONO, wrap="word",
                               relief="flat", padx=10, pady=6, height=10,
                               highlightthickness=0)
        self.err_box.pack(fill="both", expand=True, padx=4, pady=(0, 8))

        bar = tk.Frame(self.root, bg=BG)
        bar.pack(fill="x", padx=16, pady=12)
        self.btn_copy_err = LabelButton(bar, "エラーをコピー", self._copy_error,
                                        bg=BTN_ACCENT, hover=BTN_ACCENT_HOVER)
        self.btn_copy_err.pack(side="left")
        self.btn_copy_err.set_enabled(False)
        self.btn_copy_all = LabelButton(bar, "結果を全部コピー", self._copy_all)
        self.btn_copy_all.pack(side="left", padx=(10, 0))
        self.btn_close = LabelButton(bar, "閉じる", self._on_close)
        self.btn_close.pack(side="right")
        self.copied = tk.Label(bar, text="", bg=BG, fg=OK, font=FONT)
        self.copied.pack(side="left", padx=12)

        threading.Thread(target=self._worker, daemon=True).start()
        self.root.after(100, self._poll)

    # ---- called from the worker thread
    def log(self, msg=""):
        msg = str(msg)
        print(msg, flush=True)
        self.q.put(("log", msg))

    def _worker(self):
        try:
            self.task(self.log)
            self.q.put(("ok", None))
        except Exception as e:
            tb = traceback.format_exc()
            summary = str(e) if type(e).__name__ == "OBSRecordError" else \
                f"予期しないエラーが発生しました: {type(e).__name__}: {e}"
            print("\n❌ " + summary + "\n\n" + tb, flush=True)
            self.q.put(("err", (summary, tb)))

    # ---- UI thread
    def _poll(self):
        try:
            while True:
                kind, data = self.q.get_nowait()
                if kind == "log":
                    self._append(data)
                elif kind == "ok":
                    self.running = False
                    self.status.config(text="✅ 完了しました", fg=OK)
                elif kind == "err":
                    self._show_error(*data)
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _append(self, msg):
        self.lines.append(msg)
        self.log_box.configure(state="normal")
        self.log_box.insert("end", msg + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _show_error(self, summary, tb):
        self.running = False
        self.status.config(text="❌ エラーが発生しました", fg=ERR)
        recent = "\n".join(self.lines[-30:])
        self.error_text = (f"{summary}\n\n---- エラーの詳細（全文） ----\n{tb}\n"
                           f"---- 直前の経過 ----\n{recent}\n")
        self.err_box.configure(state="normal")
        self.err_box.delete("1.0", "end")
        self.err_box.insert("1.0", f"{summary}\n\n{tb}")
        self.err_box.configure(state="disabled")
        self.err_frame.pack(fill="both", expand=True, padx=16, pady=(10, 0),
                            before=self.btn_copy_err.master)
        self.btn_copy_err.set_enabled(True)
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(500, lambda: self.root.attributes("-topmost", False))

    def _flash(self, ok):
        self.copied.config(text="コピーしました" if ok else "コピーに失敗しました",
                           fg=OK if ok else ERR)
        self.root.after(2500, lambda: self.copied.config(text=""))

    def _copy_error(self):
        self._flash(copy_to_clipboard(self.error_text))

    def _copy_all(self):
        text = "\n".join(self.lines)
        if self.error_text:
            text += "\n\n" + self.error_text
        self._flash(copy_to_clipboard(text))

    def _on_close(self):
        if self.running:
            from tkinter import messagebox
            if not messagebox.askyesno("確認", "まだ処理中です。閉じてもよいですか？",
                                       parent=self.root):
                return
        self.root.destroy()

    def run(self):
        self.root.mainloop()
        return 1 if self.error_text else 0


def run_task(title, task):
    """Convenience: show the window, run task(log), exit with 0/1."""
    sys.exit(RunnerWindow(title, task).run())
