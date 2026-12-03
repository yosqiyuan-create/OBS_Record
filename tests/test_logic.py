#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_logic.py — unit tests for the parts of OBS Record that need no OBS / no screen.

Run:  python3 -m unittest discover -s tests -v      (from the obs_record folder)
HOME is redirected to a temporary folder, so nothing on the real Mac is touched.
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TMP_HOME = tempfile.mkdtemp(prefix="obsrecord_test_home_")
os.environ["HOME"] = TMP_HOME
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "obsrecord"))

import obs_common as oc            # noqa: E402
import obs_setup                    # noqa: E402
import schedule_util as su          # noqa: E402
from detector import MovieStartDetector, frame_stats   # noqa: E402
from obs_controller import ObsController                # noqa: E402


class TestPresets(unittest.TestCase):
    def test_bitrates_match_plan(self):
        self.assertEqual(oc.video_kbps("4k_high", 30), 40000)
        self.assertEqual(oc.video_kbps("4k_std", 30), 25000)
        self.assertEqual(oc.video_kbps("1080p", 30), 12000)
        # 60 fps = about 1.5x (plan ch.3)
        self.assertEqual(oc.video_kbps("4k_high", 60), 60000)
        self.assertEqual(oc.video_kbps("4k_std", 60), 38000)
        self.assertEqual(oc.video_kbps("1080p", 60), 18000)

    def test_profile_names_unique_and_backward_compatible(self):
        names = [p for *_, p in oc.all_profiles()]
        self.assertEqual(len(names), 12)
        self.assertEqual(len(set(names)), 12)
        self.assertEqual(oc.profile_name("4k_std", 30, "mkv_mp4"), "OBSRecord_4K_Std")
        self.assertEqual(oc.profile_name("1080p", 60, "mp4"), "OBSRecord_1080p_60_mp4")


class TestDiskSpace(unittest.TestCase):
    def test_two_hours_4k_std(self):
        # plan table: 4K standard 2 h ~ 23 GB (video only, 25 Mbps)
        size = oc.recording_bytes("4k_std", 30, 2 * 3600)
        self.assertAlmostEqual(size / 1e9, 22.7, delta=0.3)

    def test_required_includes_margin_and_remux(self):
        rec = oc.recording_bytes("4k_high", 30, 3600)
        self.assertEqual(oc.required_bytes("4k_high", 30, "mp4", 3600), int(rec * 1.1))
        self.assertEqual(oc.required_bytes("4k_high", 30, "mkv_mp4", 3600), int(rec * 1.1 * 2))

    def test_free_bytes_of_missing_subfolder(self):
        self.assertGreater(oc.free_bytes(os.path.join(TMP_HOME, "not", "yet", "made")), 0)

    def test_disk_label(self):
        self.assertEqual(oc.disk_label("/Volumes/USB-HDD/movies"), "外付け「USB-HDD」")
        self.assertEqual(oc.disk_label("/Users/x/Movies"), "内蔵ディスク")

    def test_volume_of(self):
        self.assertEqual(oc.volume_of("/Volumes/USB-HDD/movies"), "/Volumes/USB-HDD")
        self.assertEqual(oc.volume_of("/Users/x/Movies"), "/")


class TestFileNames(unittest.TestCase):
    def test_no_title(self):
        self.assertEqual(oc.filename_format(""), "%CCYY-%MM-%DD_%hh%mm")
        self.assertEqual(oc.filename_preview("", "mkv_mp4", datetime(2026, 11, 28, 21, 30)),
                         "2026-11-28_2130.mp4")

    def test_title_in_front_and_sanitized(self):
        self.assertEqual(oc.filename_format("プレデター"), "プレデター_%CCYY-%MM-%DD_%hh%mm")
        self.assertEqual(oc.filename_format(" a/b:c%d "), "a_b_c％d_%CCYY-%MM-%DD_%hh%mm")
        self.assertEqual(oc.filename_preview("映画", "mp4", datetime(2026, 1, 2, 3, 4)),
                         "映画_2026-01-02_0304.mp4")


class TestSchedule(unittest.TestCase):
    NOW = datetime(2026, 12, 3, 20, 0)

    def test_parse(self):
        for text, hm in [("21:00", (21, 0)), ("2130", (21, 30)), ("９：０５", (9, 5)),
                         ("21時", (21, 0)), ("21時30分", (21, 30)), ("7", (7, 0))]:
            self.assertEqual(su.parse_hhmm(text), hm, text)
        for bad in ["", "25:00", "21:61", "abc"]:
            with self.assertRaises(ValueError):
                su.parse_hhmm(bad)

    def test_window_today(self):
        s, e = su.compute_window("21:00", "23:30", now=self.NOW)
        self.assertEqual((s, e), (datetime(2026, 12, 3, 21, 0), datetime(2026, 12, 3, 23, 30)))

    def test_window_crosses_midnight(self):
        s, e = su.compute_window("23:00", "01:30", now=self.NOW)
        self.assertEqual(e, datetime(2026, 12, 4, 1, 30))

    def test_past_start_is_tomorrow(self):
        s, _ = su.compute_window("19:00", "21:00", now=self.NOW)
        self.assertEqual(s, datetime(2026, 12, 4, 19, 0))

    def test_format(self):
        self.assertEqual(su.fmt_window(datetime(2026, 12, 3, 21, 0), datetime(2026, 12, 3, 23, 30)),
                         "12/3（木）21:00 → 12/3（木）23:30（2時間30分）")


def frame(level, noise=0, seed=0):
    import random
    r = random.Random(seed)
    return bytes(max(0, min(255, level + r.randint(-noise, noise))) for _ in range(160 * 90))


class TestDetector(unittest.TestCase):
    CFG = {"dark_level": 18, "motion_level": 3.0, "audio_db": -45.0, "content_seconds": 8}

    def run_seq(self, seq):
        d = MovieStartDetector(self.CFG)
        t = 0.0
        for i, (lvl, noise, db) in enumerate(seq):
            _, trig = d.feed(frame(lvl, noise, seed=i), db, t)
            if trig:
                return t
            t += 2.0
        return None

    def test_frame_stats(self):
        mean, diff = frame_stats(frame(100), frame(100))
        self.assertAlmostEqual(mean, 100)
        self.assertEqual(diff, 0)

    def test_black_then_movie_triggers_after_content_seconds(self):
        seq = [(5, 0, None)] * 5 + [(120, 60, -20.0)] * 10
        t = self.run_seq(seq)
        self.assertIsNotNone(t)
        self.assertGreaterEqual(t - 10.0, 8.0)      # content started at t=10

    def test_already_playing_movie_does_not_trigger(self):
        self.assertIsNone(self.run_seq([(120, 60, -20.0)] * 20))

    def test_silent_motion_does_not_trigger(self):
        self.assertIsNone(self.run_seq([(5, 0, None)] * 3 + [(120, 60, -80.0)] * 20))

    def test_short_burst_resets(self):
        seq = [(5, 0, None)] * 3 + [(120, 60, -20.0)] * 2 + [(5, 0, None)] * 2 + [(120, 60, -20.0)] * 3
        self.assertIsNone(self.run_seq(seq))


class TestRemuxWait(unittest.TestCase):
    def test_returns_mp4_when_stable(self):
        d = Path(tempfile.mkdtemp())
        mkv, mp4 = d / "a.mkv", d / "a.mp4"
        mkv.write_bytes(b"x")
        mp4.write_bytes(b"y" * 10)
        clock = [0.0]
        res = ObsController.wait_for_remux(str(mkv), timeout=60, stable_sec=3,
                                           sleep=lambda s: clock.__setitem__(0, clock[0] + s),
                                           now=lambda: clock[0])
        self.assertEqual(res, str(mp4))

    def test_timeout_returns_none(self):
        d = Path(tempfile.mkdtemp())
        mkv = d / "b.mkv"
        mkv.write_bytes(b"x")
        clock = [0.0]
        res = ObsController.wait_for_remux(str(mkv), timeout=10, stable_sec=3,
                                           sleep=lambda s: clock.__setitem__(0, clock[0] + s),
                                           now=lambda: clock[0])
        self.assertIsNone(res)

    def test_direct_mp4(self):
        d = Path(tempfile.mkdtemp())
        mp4 = d / "c.mp4"
        mp4.write_bytes(b"x")
        self.assertEqual(ObsController.wait_for_remux(str(mp4)), str(mp4))


class TestSetupFiles(unittest.TestCase):
    def setUp(self):
        cfg = oc.OBS_CONFIG_DIR
        (cfg / "plugin_config" / "obs-websocket").mkdir(parents=True, exist_ok=True)
        (cfg / "global.ini").write_text("[General]\nPre19Defaults=false\nGeometry=AdnQ==AA\n\n"
                                        "[BasicWindow]\nSysTrayEnabled=false\n", encoding="utf-8")
        oc.WS_CONFIG_FILE.write_text(json.dumps({"server_password": "KEEP", "server_port": 4466,
                                                 "server_enabled": False}), encoding="utf-8")
        obs_setup.log = lambda *a, **k: None

    def test_setup_writes_expected_files(self):
        obs_setup.backup_obs_config()
        obs_setup.setup_websocket()
        obs_setup.setup_global_ini("31.1.2")
        obs_setup.write_profiles()

        ws = json.loads(oc.WS_CONFIG_FILE.read_text())
        self.assertEqual((ws["server_password"], ws["server_port"], ws["server_enabled"]),
                         ("KEEP", 4466, True))
        s = oc.load_settings()
        self.assertEqual((s["ws_password"], s["ws_port"]), ("KEEP", 4466))

        g = (oc.OBS_CONFIG_DIR / "global.ini").read_text()
        self.assertIn("Geometry=AdnQ==AA", g)           # untouched keys stay
        self.assertIn("FirstRun=true", g)
        self.assertIn("SysTrayEnabled=true", g)
        self.assertTrue((oc.OBS_CONFIG_DIR / "user.ini").exists())

        for q, fps, fmt, name in oc.all_profiles():
            ini = (oc.PROFILES_DIR / name / "basic.ini").read_text()
            enc = json.loads((oc.PROFILES_DIR / name / "recordEncoder.json").read_text())
            self.assertIn(f"FPSCommon={fps}", ini)
            self.assertIn("RecFormat2=" + ("mkv" if fmt == "mkv_mp4" else "mp4"), ini)
            self.assertIn("AutoRemux=" + ("true" if fmt == "mkv_mp4" else "false"), ini)
            self.assertIn("RecEncoder=" + oc.HEVC_ENCODER_ID, ini)
            self.assertEqual(enc["bitrate"], oc.video_kbps(q, fps))
        backups = list((oc.APP_SUPPORT_DIR / "backup").iterdir())
        self.assertEqual(len(backups), 1)

    def test_settings_defaults_and_bad_values(self):
        oc.save_settings({"quality": "nonsense", "fps": 25, "format": "avi",
                          "detector": {"audio_db": -50}})
        s = oc.load_settings()
        self.assertEqual((s["quality"], s["fps"], s["format"]), ("4k_std", 30, "mkv_mp4"))
        self.assertEqual(s["detector"]["audio_db"], -50)
        self.assertEqual(s["detector"]["content_seconds"], 8)
        self.assertEqual(s["detect_wait_limit_minutes"], 60)
        self.assertIs(s["confirm_empty_name"], True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
