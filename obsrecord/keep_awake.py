#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
keep_awake.py — v1.5
処理中にMacがスリープ・スクリーンセーバーに入るのを防ぐモジュール。

他のPythonアプリにもそのままコピーして使えるよう、
このファイル単体で完結させている(pipelineパッケージへの依存なし)。

【仕組み】
macOS標準の `caffeinate` コマンドをサブプロセスとして起動し、
その存在期間だけスリープ・ディスプレイ休止・スクリーンセーバーを抑制する。
アプリ終了やエラー時にプロセスが残らないよう、必ず terminate() する。

【使い方】
    from keep_awake import KeepAwake

    with KeepAwake(reason="字幕処理中"):
        do_long_running_task()

または手動制御:
    ka = KeepAwake()
    ka.start()
    try:
        do_long_running_task()
    finally:
        ka.stop()
"""

import subprocess
import shutil


class KeepAwake:
    """
    macOSのスリープ・スクリーンセーバーを一時的に抑制するコンテキストマネージャ。

    caffeinate のフラグ:
      -d : ディスプレイのスリープを防ぐ(スクリーンセーバーの起動も抑制される)
      -i : システムのアイドルスリープを防ぐ
      -s : AC電源接続時のシステムスリープを防ぐ
      -m : ディスクのアイドルスリープを防ぐ
    """

    def __init__(self, reason: str = "処理中"):
        self.reason = reason
        self._proc = None
        self._available = shutil.which("caffeinate") is not None

    def start(self):
        if not self._available:
            return
        if self._proc is not None:
            return  # 既に起動済み
        self._proc = subprocess.Popen(
            ["caffeinate", "-d", "-i", "-s", "-m"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def stop(self):
        if self._proc is None:
            return
        try:
            self._proc.terminate()
            self._proc.wait(timeout=3)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass
        finally:
            self._proc = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.stop()
        return False

    @property
    def is_active(self) -> bool:
        return self._proc is not None and self._proc.poll() is None
