#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
schedule_util.py — OBS Record: time helpers for scheduled recording (plan ch.5)
"""

import re
import unicodedata
from datetime import datetime, timedelta

WEEKDAYS = "月火水木金土日"


def parse_hhmm(text: str):
    """'21:00', '2100', '21時', '21時30分', '９：３０' -> (h, m). Raises ValueError."""
    t = unicodedata.normalize("NFKC", (text or "").strip())
    t = t.replace("時", ":").replace("分", "").replace(".", ":")
    m = re.fullmatch(r"(\d{1,2}):(\d{1,2})?", t) or re.fullmatch(r"(\d{1,2})(\d{2})", t) \
        or re.fullmatch(r"(\d{1,2})", t)
    if not m:
        raise ValueError(f"時刻の形式が正しくありません: {text!r}（例: 21:00）")
    h = int(m.group(1))
    mi = int(m.group(2)) if m.lastindex and m.lastindex >= 2 and m.group(2) else 0
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        raise ValueError(f"時刻の範囲が正しくありません: {text!r}")
    return h, mi


def compute_window(start_text: str, end_text: str, now: datetime = None):
    """
    Start: today if still ahead, otherwise tomorrow.
    End: the first such time after the start (may be the next day).
    """
    now = now or datetime.now()
    sh, sm = parse_hhmm(start_text)
    eh, em = parse_hhmm(end_text)
    start = now.replace(hour=sh, minute=sm, second=0, microsecond=0)
    if start <= now:
        start += timedelta(days=1)
    end = start.replace(hour=eh, minute=em)
    if end <= start:
        end += timedelta(days=1)
    return start, end


def fmt_dt(dt: datetime) -> str:
    return f"{dt.month}/{dt.day}（{WEEKDAYS[dt.weekday()]}）{dt.hour:02d}:{dt.minute:02d}"


def fmt_window(start: datetime, end: datetime) -> str:
    dur = int((end - start).total_seconds())
    h, rem = divmod(dur, 3600)
    return f"{fmt_dt(start)} → {fmt_dt(end)}（{h}時間{rem // 60:02d}分）"
