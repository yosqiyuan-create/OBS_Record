#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gui_scenario.py — drives the real OBS Record window against fake_obs.py.

Linux test only (Xvfb + fake macOS commands in tests/shims). It exercises the
app's own code paths — buttons' handlers, dialogs, timers, OBS requests — and
saves screenshots. It cannot prove anything about real OBS, the Elgato or
macOS permissions; those are listed as 未確認 in the README.

Usage (from obs_record/):  xvfb-run -s "-screen 0 1400x1150x24" python3 tests/gui_scenario.py OUTDIR
"""

import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="obsrec_shots_"))
OUT.mkdir(parents=True, exist_ok=True)

FAKE_HOME = Path(tempfile.mkdtemp(prefix="obsrec_home_"))
FAKE_DIR = Path(tempfile.mkdtemp(prefix="obsrec_fake_"))
REC_DIR = FAKE_HOME / "Movies" / "録画テスト"
REC_DIR.mkdir(parents=True)
os.environ["HOME"] = str(FAKE_HOME)
os.environ["FAKE_DIR"] = str(FAKE_DIR)
os.environ["PATH"] = f"{HERE / 'shims'}:{os.environ['PATH']}"
(FAKE_DIR / "obs_running").write_text("1")
(FAKE_DIR / "calls.log").write_text("")

sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "obsrecord"))

import tkinter as tk                       # noqa: E402
from tkinter import filedialog, messagebox  # noqa: E402

from fake_obs import FakeOBS               # noqa: E402

fake = FakeOBS()
fake.start()

# ---- answer every modal question automatically (they would block a script)
ANSWERS = []


def _auto(kind, default):
    def f(title=None, message=None, **kw):
        ANSWERS.append((kind, title, message))
        return default
    return f


messagebox.showinfo = _auto("info", "ok")
messagebox.showwarning = _auto("warning", "ok")
messagebox.askyesno = _auto("yesno", True)
PICK = {"folder": str(REC_DIR)}          # what the (patched) folder chooser answers
filedialog.askdirectory = lambda **kw: PICK["folder"]

import obs_common as oc                    # noqa: E402
oc.save_settings({"ws_port": 4455, "ws_password": ""})
# the test machine's real free space is irrelevant: pretend there is 1 TB unless a step says otherwise
REAL_FREE = oc.free_bytes
oc.free_bytes = lambda f: int(1e12)
import app as appmod                        # noqa: E402
import dialogs                              # noqa: E402

results = []          # (name, ok, detail)
calls = queue.Queue()
APP = None


def call(fn, *a):
    """Run fn on the Tk thread and return its result."""
    done = threading.Event()
    box = {}

    def run():
        try:
            box["v"] = fn(*a)
        except Exception as e:
            box["e"] = e
        done.set()
    calls.put(run)
    if not done.wait(30):
        raise TimeoutError("Tk thread did not answer")
    if "e" in box:
        raise box["e"]
    return box.get("v")


def wait_until(pred, timeout=20, what=""):
    end = time.time() + timeout
    while time.time() < end:
        if call(pred):
            return True
        time.sleep(0.25)
    raise AssertionError(f"timed out waiting for: {what}")


def shot(name):
    call(lambda: APP.root.update())
    time.sleep(0.6)
    subprocess.run(["import", "-window", "root", str(OUT / f"{name}.png")], check=False)


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail else ""), flush=True)


def toplevels(cls):
    return [w for w in APP.root.winfo_children() if isinstance(w, cls)]


def log_text():
    return APP.log_box.get("1.0", "end")


def reqs(t):
    return [d for (rt, d) in fake.requests if rt == t]


def confirm_dialog_ok(name="テスト"):
    """Fill 録画名 in the open confirm dialog and press its OK button."""
    wait_until(lambda: toplevels(dialogs.SaveConfirmDialog), what="save dialog")
    d = call(lambda: toplevels(dialogs.SaveConfirmDialog)[0])
    call(lambda: d.title_var.set(name))
    call(d.ok)


def record_once(seconds=2.5, name="テスト"):
    call(APP.on_record_button)
    confirm_dialog_ok(name)
    wait_until(lambda: APP.rec is not None, what="recording started")
    time.sleep(seconds)


def stop_and_wait():
    call(APP.on_stop_button)
    wait_until(lambda: APP.rec is None and not APP.rec_busy, what="recording stopped")


# ======================================================================= scenario
def scenario():
    wait_until(lambda: APP.ctrl.state == "connected" and APP.ctrl.sources_ok, 30, "connected")
    shot("01_起動直後")
    check("画面: 普段はスクロールなしで全部収まる（1100×980）", not call(lambda: APP.scroller.scrolling))
    check("起動: OBS に接続して Elgato を登録", "OBS Record" in fake.collections and
          "Elgato 映像" in fake.inputs and "Elgato 音声" in fake.inputs)
    check("起動: OBS 標準マイクをミュート",
          any(d.get("inputName") == "マイク/AUX" and d.get("inputMuted") for d in reqs("SetInputMute")))
    check("画面: タイトルに by Urushihara とバージョン",
          "by Urushihara" in APP.root.title() and oc.APP_VERSION in APP.root.title())

    # ---- F1 + ch.7: no folder yet -> warning, confirm dialog blocks OK
    call(APP.on_record_button)
    wait_until(lambda: toplevels(dialogs.SaveConfirmDialog), what="confirm dialog")
    dlg = call(lambda: toplevels(dialogs.SaveConfirmDialog)[0])
    shot("02_保存先未選択の確認画面")
    check("保存先未選択: 警告が出る", any(k == "warning" and "保存先" in (t or "") for k, t, _ in ANSWERS))
    check("保存先未選択: 開始ボタンが押せない", not call(lambda: dlg.ok_btn.enabled))
    call(dlg.choose_folder)
    shot("03_保存先選択後の確認画面")
    check("保存先選択後: 開始ボタンが押せる", call(lambda: dlg.ok_btn.enabled))
    check("確認画面: 録画名の欄が一番上で、入力できる状態",
          call(lambda: dlg.focus_get() is dlg.name_ent))
    call(lambda: dlg.title_var.set("テスト映画"))
    call(dlg.ok)
    wait_until(lambda: APP.rec is not None, what="recording")
    time.sleep(3)
    shot("04_録画中")
    check("録画開始: OBS が録画中", fake.recording)
    check("録画開始: 4K標準/30/MKV のプロファイル", fake.profile == "OBSRecord_4K_Std", fake.profile)
    check("録画開始: 保存先を OBS に反映", fake.params[("AdvOut", "RecFilePath")] == str(REC_DIR))
    check("録画開始: ファイル名（タイトル＋日付_時刻）",
          fake.params[("Output", "FilenameFormatting")] == "テスト映画_%CCYY-%MM-%DD_%hh%mm")
    check("録画中: 経過時間が進む", call(lambda: APP.clock_lbl.cget("text")) != "0:00:00",
          call(lambda: APP.clock_lbl.cget("text")))
    check("録画中: スリープ防止 ON", "caffeinate" in (FAKE_DIR / "calls.log").read_text())

    n_start = len(reqs("StartRecord"))
    call(APP.on_record_button)
    time.sleep(0.5)
    check("二重開始しない", len(reqs("StartRecord")) == n_start and
          not toplevels(dialogs.SaveConfirmDialog))

    stop_and_wait()
    wait_until(lambda: "MP4 への変換が終わりました" in log_text(), 20, "remux done")
    shot("05_停止とMP4変換の完了")
    mp4s = list(REC_DIR.glob("テスト映画_*.mp4"))
    check("停止: MKV→MP4 の完了を確認", len(mp4s) == 1, str(mp4s))
    check("録画後: 録画名の欄が空に戻る", call(lambda: APP.title_var.get()) == "")

    # ---- 録画名が空欄: ask "戻って入力する / このまま録画する"
    from dialogs import EmptyNameDialog
    call(APP.on_record_button)
    wait_until(lambda: toplevels(dialogs.SaveConfirmDialog), what="dialog")
    dlg = call(lambda: toplevels(dialogs.SaveConfirmDialog)[0])
    shot("05b_録画名が空の確認画面")
    call(dlg.ok)
    wait_until(lambda: dlg.winfo_children() and [w for w in dlg.winfo_children()
                                                 if isinstance(w, EmptyNameDialog)], 10, "empty-name prompt")
    shot("05c_録画名が空欄の確認")
    nd = call(lambda: [w for w in dlg.winfo_children() if isinstance(w, EmptyNameDialog)][0])
    check("録画名が空: 確認が出て、まだ録画しない", APP.rec is None and not APP.rec_busy and
          "このまま自動の名前（日付_時刻）で録画しますか" in call(
              lambda: " ".join(w.cget("text") for w in nd.winfo_children() if isinstance(w, tk.Label))))
    call(nd.back)
    check("「戻って入力する」: 確認画面に戻り録画名の欄にカーソル",
          call(lambda: dlg.winfo_exists()) and call(lambda: dlg.focus_get() is dlg.name_ent) and APP.rec is None)
    call(dlg.ok)
    wait_until(lambda: [w for w in dlg.winfo_children() if isinstance(w, EmptyNameDialog)], 10, "prompt again")
    call(lambda: [w for w in dlg.winfo_children() if isinstance(w, EmptyNameDialog)][0].go())
    wait_until(lambda: APP.rec is not None, 15, "recording without name")
    check("「このまま録画する」: 日付_時刻の名前で録画",
          fake.params[("Output", "FilenameFormatting")] == "%CCYY-%MM-%DD_%hh%mm")
    stop_and_wait()

    # ---- 設定: 保存場所 -> OBS right away; the empty-name question can be turned off
    REC_DIR2 = FAKE_HOME / "Movies" / "録画テスト2"
    PICK["folder"] = str(REC_DIR2)
    call(APP.open_settings)
    wait_until(lambda: toplevels(dialogs.SettingsDialog), 10, "settings")
    sd = call(lambda: toplevels(dialogs.SettingsDialog)[0])
    n_dir = len(reqs("SetRecordDirectory"))
    call(sd.choose_folder)
    wait_until(lambda: len(reqs("SetRecordDirectory")) > n_dir, 10, "SetRecordDirectory")
    check("設定: 保存場所をすぐ OBS に反映", reqs("SetRecordDirectory")[-1] == {"recordDirectory": str(REC_DIR2)}
          and fake.params[("AdvOut", "RecFilePath")] == str(REC_DIR2))
    check("設定: 空き容量はそのフォルダのディスクで表示",
          "内蔵ディスク" in call(lambda: sd.disk_lbl.cget("text")) and
          "内蔵ディスク" in call(lambda: APP.free_lbl.cget("text")), call(lambda: sd.disk_lbl.cget("text")))
    call(sd.toggle_confirm)
    shot("05d_設定画面")
    check("設定: 空欄の確認を OFF にできる（保存される）", oc.load_settings()["confirm_empty_name"] is False)
    call(sd.destroy)
    call(APP.on_record_button)
    wait_until(lambda: toplevels(dialogs.SaveConfirmDialog), what="dialog")
    dlg = call(lambda: toplevels(dialogs.SaveConfirmDialog)[0])
    call(dlg.ok)
    wait_until(lambda: APP.rec is not None, 15, "recording without prompt")
    check("確認 OFF: 空欄でもそのまま録画", fake.params[("AdvOut", "RecFilePath")] == str(REC_DIR2))
    stop_and_wait()
    call(APP.open_settings)
    sd = call(lambda: toplevels(dialogs.SettingsDialog)[0])
    call(sd.toggle_confirm)
    PICK["folder"] = str(REC_DIR)
    call(sd.choose_folder)
    call(sd.destroy)
    check("設定: 確認を ON に戻せる", oc.load_settings()["confirm_empty_name"] is True)
    n_dir = len(reqs("SetRecordDirectory"))
    fake.stop()
    wait_until(lambda: APP.ctrl.state != "connected", 15, "lost")
    fake.start()
    wait_until(lambda: len(reqs("SetRecordDirectory")) > n_dir, 40, "re-applied after reconnect")
    check("再接続: 保存場所を OBS に反映し直す", reqs("SetRecordDirectory")[-1] == {"recordDirectory": str(REC_DIR)})

    # ---- settings switch (F4/F10/F11) reflected in OBS
    call(APP.set_quality, "4k_high")
    call(APP.set_fps, 60)
    call(APP.set_format, "mp4")
    shot("06_設定切替")
    record_once(1.5)
    check("設定切替: 4K高画質/60/MP4 のプロファイル", fake.profile == "OBSRecord_4K_High_60_mp4", fake.profile)
    call(lambda: APP.set_quality("1080p"))
    check("録画中は画質を変更できない", APP.s["quality"] == "4k_high")
    stop_and_wait()
    check("MP4 直接: 変換待ちをしない", "MP4 への変換が終わるのを待っています" not in log_text().split("4K 高画質 / 60コマ")[-1])
    call(APP.set_quality, "4k_std")
    call(APP.set_fps, 30)
    call(APP.set_format, "mkv_mp4")

    # ---- ch.7 low space
    oc.free_bytes = lambda f: int(40e9)      # 4K std 3 h needs ~75 GB, 1080p/30 ~36 GB
    call(APP.on_record_button)
    wait_until(lambda: toplevels(dialogs.SaveConfirmDialog), what="dialog")
    dlg = call(lambda: toplevels(dialogs.SaveConfirmDialog)[0])
    shot("07_空き容量不足の警告")
    check("容量不足: 警告が出て通常の開始ボタンが押せない",
          call(lambda: dlg.warn.winfo_ismapped()) and not call(lambda: dlg.ok_btn.enabled))
    check("容量不足: 「このまま録画する」は押せる", call(lambda: dlg.anyway_btn.enabled))
    call(dlg.toggle_lower)
    shot("08_画質を下げる候補")
    opts = call(lambda: [w.cget("text") for w in dlg.lower_box.winfo_children()])
    check("画質を下げる: 下げた場合の容量を表示", any("必要" in o for o in opts), " / ".join(opts))
    call(lambda: dlg.pick_quality("1080p", 30))
    check("画質を下げる: 足りれば開始ボタンが押せる", call(lambda: dlg.ok_btn.enabled))
    call(dlg.destroy)
    oc.free_bytes = lambda f: int(1e12)

    # ---- F6 time limit (stop_at reached -> automatic stop)
    call(APP.quick_stop, 150)
    check("時間指定: 早押しで 2時間30分 ON", APP.s["stop_after_enabled"] and APP.s["stop_after_minutes"] == 150)
    record_once(1.0)
    check("時間指定: 停止予定が表示される", "停止予定" in call(lambda: APP.limit_lbl.cget("text")))
    shot("09_時間指定で録画中")
    call(lambda: APP.rec.__setitem__("stop_at", datetime.now() + timedelta(seconds=2)))
    wait_until(lambda: APP.rec is None and not APP.rec_busy, 15, "auto stop")
    check("時間指定: 時刻になったら自動停止", "時間指定で終了" in log_text())
    call(APP.toggle_stop_after)        # OFF again

    # ---- F5 schedule: confirm dialog, then a short real run
    call(lambda: APP.sched_start.set("21:00"))
    call(lambda: APP.sched_end.set("23:30"))
    call(APP.set_schedule)
    wait_until(lambda: toplevels(dialogs.SaveConfirmDialog), what="schedule dialog")
    shot("10_予約の確認画面")
    confirm_dialog_ok("テスト")
    check("予約: 予約内容が画面に出る", "予約中" in call(lambda: APP.sched_lbl.cget("text")))
    shot("11_予約中")
    check("予約: 設定ファイルに保存", oc.load_settings()["schedule"] is not None)
    # move the window to "now" so the test does not wait until 21:00
    call(lambda: APP.schedule.update(start=datetime.now() + timedelta(seconds=2),
                                     end=datetime.now() + timedelta(seconds=9)))
    wait_until(lambda: APP.rec is not None and APP.rec["mode"] == "schedule", 15, "schedule start")
    shot("12_予約録画中")
    check("予約: 開始時刻に録画開始", True)
    wait_until(lambda: APP.rec is None and not APP.rec_busy and APP.schedule is None, 20, "schedule end")
    check("予約: 終了時刻に停止して予約を解除", "予約の終了時刻" in log_text())

    # ---- error window with copy button
    fake.fail["StartRecord"] = "テスト用のエラー: エンコーダーを初期化できません"
    call(APP.on_record_button)
    wait_until(lambda: toplevels(dialogs.SaveConfirmDialog), what="dialog")
    confirm_dialog_ok("テスト")
    from ui_kit import ErrorDialog
    wait_until(lambda: toplevels(ErrorDialog), 15, "error dialog")
    shot("13_エラーの窓")
    ed = call(lambda: toplevels(ErrorDialog)[0])
    call(ed._copy)
    clip = (FAKE_DIR / "clipboard.txt").read_text() if (FAKE_DIR / "clipboard.txt").exists() else ""
    check("エラー: 全文を表示し、コピーできる", "エンコーダーを初期化できません" in clip and "Traceback" in clip)
    call(ed.destroy)
    check("エラー後: 録画中にならない", APP.rec is None and not APP.rec_busy)
    del fake.fail["StartRecord"]

    # ---- F2 preview
    call(APP.open_preview)
    wait_until(lambda: reqs("OpenSourceProjector"), 10, "projector")
    check("プレビュー: 映像だけの窓を開く命令", reqs("OpenSourceProjector")[-1] ==
          {"sourceName": "Elgato 映像", "monitorIndex": -1})

    # ---- F12 first-run check
    fake.picture, fake.audio_mul = "moving", 0.3
    call(APP.first_run_check)
    wait_until(lambda: APP.s.get("perm_av_ok") is not None, 30, "perm check")
    shot("14_初回チェック後")
    check("初回チェック: 許可状態が ✅", APP.s.get("perm_av_ok") is True and APP.s.get("perm_shutdown_ok") is True,
          call(lambda: APP.perm_lbl.cget("text")))

    # ---- F7 movie-start detection (fast settings for the test)
    APP.s["detector"].update(interval_sec=0.5, content_seconds=2)
    fake.picture, fake.audio_mul = "black", 0.0
    call(APP.toggle_detect)
    wait_until(lambda: toplevels(dialogs.SaveConfirmDialog), what="detect dialog")
    confirm_dialog_ok("テスト")
    wait_until(lambda: "映画の開始を待っています" in APP.detect_lbl.cget("text"), 15, "armed")
    shot("15_自動検知で待機中")
    fake.picture, fake.audio_mul = "moving", 0.3
    wait_until(lambda: APP.rec is not None and APP.rec["mode"] == "detect", 20, "detect start")
    shot("16_自動検知で録画開始")
    check("自動検知: 黒画面→映像＋音で録画開始", True)
    stop_and_wait()

    # ---- OBS crash / disconnect -> red display, automatic reconnection
    fake.stop()
    wait_until(lambda: APP.ctrl.state in ("disconnected", "obs_closed", "connecting"), 15, "lost")
    time.sleep(1.5)
    shot("17_OBSと切断")
    check("切断: 画面に赤で表示", "conn" in APP.banners and
          call(lambda: APP.conn_lbl.cget("fg")) in ("#ff6b6b",) or APP.ctrl.state == "connecting",
          call(lambda: APP.conn_lbl.cget("text")))
    fake.start()
    wait_until(lambda: APP.ctrl.state == "connected" and "conn" not in APP.banners, 40, "reconnected")
    check("切断: 自動で接続し直す", True)

    # ---- Elgato missing
    fake.devices_present = False
    threading.Thread(target=APP.ctrl.setup_sources, daemon=True).start()
    wait_until(lambda: "elgato" in APP.banners, 15, "elgato banner")
    shot("18_Elgatoが見つからない")
    check("Elgato なし: 画面で知らせる", "elgato" in APP.banners)
    fake.devices_present = True
    threading.Thread(target=APP.ctrl.setup_sources, daemon=True).start()
    wait_until(lambda: "elgato" not in APP.banners, 15, "elgato back")

    # ---- settings persisted
    s = oc.load_settings()
    check("設定の保存: 保存先・画質・確認の設定", s["save_folder"] == str(REC_DIR) and s["quality"] == "4k_std"
          and s["confirm_empty_name"] is True)

    # ---- the busiest screen: two banners, a schedule, the detector waiting, saved-file info
    def busy():
        APP.set_banner("conn", "OBS との接続が切れました。自動で接続し直しています。")
        APP.set_banner("disk", "空き容量が少なくなっています（残り約 8 分ぶん / 3.2 GB）", "warn")
        APP.schedule = {"start": datetime.now() + timedelta(hours=2), "end": datetime.now() + timedelta(hours=4),
                        "save_folder": str(REC_DIR), "title": "", "quality": "4k_std", "fps": 30,
                        "format": "mkv_mp4", "running": False}
        APP._refresh_schedule()
        APP.detect_lbl.config(text="映画の開始を待っています。映像: 真っ黒（明るさ 5 / 動き 0.0）・音なし\n待機の残り 0:59:12")
        APP.saved_info = "保存しました: テスト映画_2026-12-03_2130.mp4\n（場所: /Volumes/外付けHDD/映画/録画テスト）"
        APP._refresh_rec()
    call(busy)
    shot("20_いちばん表示が多い時")
    def reachable():
        # either everything fits, or a scrollbar appears and scrolling down shows the last row
        APP.root.update()
        sc = APP.scroller
        bottom = sc.canvas.winfo_rooty() + sc.canvas.winfo_height()
        if not sc.scrolling:
            b = APP.btn_shutdown.winfo_rooty() + APP.btn_shutdown.winfo_height()
            return b <= bottom, ("fits", b, bottom)
        sc.canvas.yview_moveto(1.0)
        APP.root.update()
        b = APP.btn_shutdown.winfo_rooty() + APP.btn_shutdown.winfo_height()
        return b <= bottom, ("scroll", b, bottom)
    ok, detail = call(reachable)
    shot("21_スクロールして下の段を表示")
    check("画面: 表示が多い時も下の段まで見られる", ok, str(detail))
    call(lambda: APP.scroller.canvas.yview_moveto(0))
    def unbusy():
        APP.set_banner("conn")
        APP.set_banner("disk")
        APP.schedule = None
        APP._refresh_schedule()
    call(unbusy)

    # ---- F8 shutdown after recording (last: it stops the OBS monitor)
    class FastCountdown(dialogs.CountdownDialog):
        def __init__(self, master, seconds, *a, **k):
            super().__init__(master, 3, *a, **k)
    appmod.CountdownDialog = FastCountdown
    call(APP.toggle_shutdown)
    check("電源オフ: ON にできる", APP.s["shutdown_after"])
    record_once(1.0)
    stop_and_wait()
    wait_until(lambda: toplevels(dialogs.CountdownDialog), 20, "countdown")
    shot("19_電源オフのカウントダウン")
    check("電源オフ: MP4 変換の完了後にカウントダウン",
          log_text().rfind("MP4 への変換が終わりました") < log_text().rfind("60 秒後に電源を切ります"))
    wait_until(lambda: "SHUTDOWN" in (FAKE_DIR / "calls.log").read_text(), 20, "shutdown called")
    check("電源オフ: macOS のシャットダウン命令を送る", True)
    check("電源オフ: 先に OBS を終了", "to quit" in (FAKE_DIR / "calls.log").read_text())


def driver():
    try:
        scenario()
    except Exception:
        tb = traceback.format_exc()
        print(tb, flush=True)
        results.append(("シナリオが途中で止まった", False, tb))
        try:
            shot("99_止まった時の画面")
        except Exception:
            pass
    finally:
        (OUT / "log.txt").write_text(log_text_safe(), encoding="utf-8")
        calls.put(lambda: APP.root.destroy())


def log_text_safe():
    try:
        return call(log_text)
    except Exception:
        return ""


def pump():
    try:
        while True:
            calls.get_nowait()()
    except queue.Empty:
        pass
    try:
        APP.root.after(50, pump)
    except Exception:
        pass


if __name__ == "__main__":
    APP = appmod.App()
    APP.root.geometry("1100x980+10+10")
    APP.root.after(50, pump)
    threading.Thread(target=driver, daemon=True).start()
    APP.root.mainloop()
    passed = sum(1 for _, ok, _ in results if ok)
    lines = [f"{'PASS' if ok else 'FAIL'}  {n}" + (f"  ({d.splitlines()[-1] if d else ''})" if not ok else "")
             for n, ok, d in results]
    summary = f"{passed}/{len(results)} PASS\n" + "\n".join(lines)
    (OUT / "results.txt").write_text(summary, encoding="utf-8")
    print("\n" + summary)
    shutil.rmtree(FAKE_HOME, ignore_errors=True)
    os._exit(0 if passed == len(results) else 1)
