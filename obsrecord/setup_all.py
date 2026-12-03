#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
setup_all.py — OBS Record setup, shown in a progress/error window:
  1. OBS settings (obs_setup.py)
  2. build "OBS Record.app" on the Desktop (build_app.py)
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import obs_common as oc          # noqa: E402
import obs_setup                 # noqa: E402
import build_app                 # noqa: E402
from runner_window import run_task   # noqa: E402


def task(log):
    log(f"OBS Record v{oc.APP_VERSION} セットアップ")
    log("")
    log("【1】OBS の設定")
    obs_setup.main(log)
    log("")
    log("【2】アプリの作成")
    build_app.build(log)
    log("")
    log("✅ セットアップが終わりました。")
    log("   デスクトップの「OBS Record」をダブルクリックして起動してください。")
    log("   起動したら、最初に画面右下の「初回チェック」を押してください。")


if __name__ == "__main__":
    run_task(f"OBS Record v{oc.APP_VERSION} セットアップ", task)
