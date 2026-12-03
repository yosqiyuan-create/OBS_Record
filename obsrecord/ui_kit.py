#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ui_kit.py — OBS Record shared UI parts

  - dark-theme colors and fonts
  - LabelButton (tk.Button ignores colors under the macOS Aqua theme)
  - copy_to_clipboard (pbcopy)
  - ErrorDialog: shows the full error text with an "エラーをコピー" button
"""

import subprocess
import traceback
import tkinter as tk

BG = "#1e1e2e"
PANEL = "#2a2a3c"
PANEL2 = "#33334a"
FG = "#e6e6f0"
SUB = "#9a9ab0"
OK = "#8ae234"
WARN = "#f5c542"
ERR = "#ff6b6b"
ERR_BG = "#3a1e24"
WARN_BG = "#3a3320"
BTN = "#3d3d55"
BTN_HOVER = "#55557a"
BTN_SELECTED = "#3a6ea5"
BTN_SELECTED_HOVER = "#4a82bd"
REC = "#c0392b"
REC_HOVER = "#e04a3a"
STOP = "#4b4b63"
STOP_HOVER = "#62627e"
GREEN = "#2e7d4f"
GREEN_HOVER = "#3a9a63"
DISABLED = "#303044"          # a disabled button still looks like a button

FONT = ("Hiragino Sans", 14)
FONT_SMALL = ("Hiragino Sans", 12)
FONT_BOLD = ("Hiragino Sans", 15, "bold")
FONT_TITLE = ("Hiragino Sans", 20, "bold")
FONT_BIG = ("Hiragino Sans", 26, "bold")
FONT_CLOCK = ("Menlo", 30, "bold")
MONO = ("Menlo", 12)


def copy_to_clipboard(text: str) -> bool:
    try:
        subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
        return True
    except Exception:
        return False


class LabelButton(tk.Label):
    """A big, colorable button made from a Label."""

    def __init__(self, master, text, command, bg=BTN, hover=BTN_HOVER,
                 font=FONT, padx=18, pady=10, **kw):
        super().__init__(master, text=text, bg=bg, fg="white", font=font,
                         padx=padx, pady=pady, cursor="hand2", **kw)
        self._bg, self._hover, self._command = bg, hover, command
        self._enabled = True
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", self._on_click)

    def _on_enter(self, _e):
        if self._enabled:
            self.config(bg=self._hover)

    def _on_leave(self, _e):
        self.config(bg=self._bg if self._enabled else DISABLED)

    def _on_click(self, e):
        if not self._enabled:
            return
        # only fire if released over the button
        if 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            self._command()

    def set_enabled(self, enabled: bool):
        self._enabled = enabled
        self.config(bg=self._bg if enabled else DISABLED, fg="white" if enabled else SUB,
                    cursor="hand2" if enabled else "arrow")

    def set_colors(self, bg, hover):
        self._bg, self._hover = bg, hover
        if self._enabled:
            self.config(bg=bg)

    @property
    def enabled(self):
        return self._enabled


class AutoScrollFrame(tk.Frame):
    """
    A frame whose content (self.inner) scrolls vertically only when it does not fit.
    Normally everything fits and no scrollbar is shown; with several warning banners
    or a small screen the bottom rows stay reachable instead of being cut off.
    """

    def __init__(self, master, bg=BG, **kw):
        super().__init__(master, bg=bg, **kw)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.sb = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self._sb_shown = False
        self.inner.bind("<Configure>", lambda e: self._update())
        self.canvas.bind("<Configure>", self._on_canvas)
        self.bind("<Enter>", lambda e: self.bind_all("<MouseWheel>", self._wheel) or
                  self.bind_all("<Button-4>", self._wheel) or self.bind_all("<Button-5>", self._wheel))
        self.bind("<Leave>", lambda e: self.unbind_all("<MouseWheel>") or
                  self.unbind_all("<Button-4>") or self.unbind_all("<Button-5>"))

    def _on_canvas(self, e):
        self.canvas.itemconfigure(self._win, width=e.width)
        self._update()

    def _update(self):
        self.canvas.configure(scrollregion=(0, 0, self.inner.winfo_reqwidth(),
                                            self.inner.winfo_reqheight()))
        need = self.inner.winfo_reqheight() > self.canvas.winfo_height() + 1
        if need and not self._sb_shown:
            self.sb.pack(side="right", fill="y", before=self.canvas)
            self._sb_shown = True
        elif not need and self._sb_shown:
            self.sb.pack_forget()
            self.canvas.yview_moveto(0)
            self._sb_shown = False

    @property
    def scrolling(self):
        return self._sb_shown

    def _wheel(self, e):
        if not self._sb_shown:
            return
        if getattr(e, "num", None) == 4:
            step = -1
        elif getattr(e, "num", None) == 5:
            step = 1
        else:
            d = e.delta
            step = -int(d / 120) if abs(d) >= 120 else (-1 if d > 0 else 1)
        self.canvas.yview_scroll(step, "units")


class ErrorDialog(tk.Toplevel):
    """Full error text in red, with copy and close buttons."""

    def __init__(self, master, summary: str, detail: str = ""):
        super().__init__(master)
        self.title("OBS Record エラー")
        self.configure(bg=BG)
        self.geometry("760x480")
        self.minsize(520, 320)
        self.text = summary + ("\n\n---- エラーの詳細（全文） ----\n" + detail if detail else "")

        tk.Label(self, text="❌ エラーが発生しました", bg=BG, fg=ERR, font=FONT_BOLD,
                 anchor="w").pack(fill="x", padx=16, pady=(14, 6))
        bar = tk.Frame(self, bg=BG)
        bar.pack(side="bottom", fill="x", padx=16, pady=12)
        frame = tk.Frame(self, bg=ERR_BG)
        frame.pack(fill="both", expand=True, padx=16)
        box = tk.Text(frame, bg=ERR_BG, fg=ERR, font=MONO, wrap="word", relief="flat",
                      padx=10, pady=8, highlightthickness=0, height=12)
        sb = tk.Scrollbar(frame, command=box.yview)
        box.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        box.pack(side="left", fill="both", expand=True)
        box.insert("1.0", self.text)
        box.configure(state="disabled")

        LabelButton(bar, "エラーをコピー", self._copy, bg=REC, hover=REC_HOVER).pack(side="left")
        self.msg = tk.Label(bar, text="", bg=BG, fg=OK, font=FONT_SMALL)
        self.msg.pack(side="left", padx=12)
        LabelButton(bar, "閉じる", self.destroy).pack(side="right")

        self.lift()
        self.attributes("-topmost", True)
        self.after(600, lambda: self.winfo_exists() and self.attributes("-topmost", False))

    def _copy(self):
        ok = copy_to_clipboard(self.text)
        self.msg.config(text="コピーしました" if ok else "コピーに失敗しました",
                        fg=OK if ok else ERR)
        self.after(2500, lambda: self.winfo_exists() and self.msg.config(text=""))


def show_exception(master, exc: BaseException, context: str = ""):
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    if type(exc).__name__ == "OBSRecordError":
        summary = str(exc)
    elif type(exc).__name__ == "OBSSDKRequestError":
        summary = (f"OBS が命令「{getattr(exc, 'req_name', '?')}」を受け付けませんでした"
                   f"（コード {getattr(exc, 'code', '?')}）。\n{exc}")
    elif type(exc).__name__ in ("OBSSDKTimeoutError", "WebSocketTimeoutException"):
        summary = f"OBS から返事がありませんでした（時間切れ）。\n{type(exc).__name__}: {exc}"
    else:
        summary = f"予期しないエラーが発生しました: {type(exc).__name__}: {exc}"
    if context:
        summary = f"{context}\n{summary}"
    return ErrorDialog(master, summary, tb)
