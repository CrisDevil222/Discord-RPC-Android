"""Unit tests for ADB parsing, metadata resolution, detectors, and session grace period."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

from core.adb_client import (
    AdbClient,
    DeviceSnapshot,
    parse_adb_devices,
    parse_battery_level,
    parse_dumpsys_game,
    parse_foreground_activity,
    parse_mdns_services,
    parse_screen_awake,
)
from core.app_icon import create_brand_icon_image, ensure_ico_file
from core.config import (
    CONFIG_SCHEMA_VERSION,
    DEFAULT_CLIENT_ID,
    AppConfig,
    GameRegistry,
    apply_performance_preset,
    ensure_user_config_exists,
    load_config,
    resolve_resource_path,
    save_config,
)
from core.i18n import (
    normalize_language,
    preset_key_to_label,
    preset_label_to_key,
    tr,
)
from core.metadata_resolver import GameMetadata, MetadataResolver
from core.screen_grabber import find_scrcpy_executable, is_valid_scrcpy_window_candidate, trim_black_letterbox
from core.session import RpcSessionController
from core.updater import _clean_env_for_detached_relaunch, check_for_updates
from core.version import is_newer_version, parse_version
from core.vision import (
    compute_frame_signature,
    crop_roi,
    frames_changed,
    fuzzy_match_dict,
    normalize_frame_for_vision,
)
from detectors import create_detector
from detectors.codm import CodmDetector
from detectors.generic import GenericGameDetector
from detectors.moba import MobaDetector, extract_rank_from_text
from detectors.pubg_mobile import PubgMobileDetector
from tools.learn_modes import compute_ui_signature, frames_differ


class AdbParsingTests(unittest.TestCase):
    def test_parse_adb_devices(self) -> None:
        raw = (
            "List of devices attached\n"
            "10AEBK1AH1001AJ        device product:PD2426 model:V2426A device:PD2426 transport_id:1\n"
            "192.168.1.50:37891     unauthorized transport_id:2\n"
        )
        devices = parse_adb_devices(raw)
        self.assertEqual(len(devices), 2)
        self.assertEqual(devices[0].serial, "10AEBK1AH1001AJ")
        self.assertEqual(devices[0].state, "device")
        self.assertEqual(devices[0].model, "V2426A")
        self.assertEqual(devices[1].state, "unauthorized")

    def test_parse_mdns_services(self) -> None:
        raw = "adb-10AEBK1AH1001AJ-abc\t_adb-tls-connect._tcp\t192.168.1.25:41235\n"
        self.assertEqual(parse_mdns_services(raw), ["192.168.1.25:41235"])

    def test_parse_foreground_activity_prioritizes_activity_manager(self) -> None:
        act_out = (
            "      topResumedActivity=ActivityRecord{250554318 u0 com.vng.pubgmobile/com.epicgames.ue4.SplashActivity t8 d0}\n"
            "  ResumedActivity: ActivityRecord{250554318 u0 com.vng.pubgmobile/com.epicgames.ue4.SplashActivity t8 d0}\n"
        )
        win_out = "  mCurrentFocus=Window{123 u0 com.android.systemui/com.android.systemui.StatusBar}\n"
        pkg, act = parse_foreground_activity(act_out, win_out)
        self.assertEqual(pkg, "com.vng.pubgmobile")
        self.assertEqual(act, "com.epicgames.ue4.SplashActivity")

    def test_parse_foreground_activity_falls_back_to_window(self) -> None:
        win_out = "  mCurrentFocus=Window{5dcb162 u0 com.garena.game.kgvn/com.garena.game.kgtw.SGameActivity type=1}\n"
        pkg, act = parse_foreground_activity("", win_out)
        self.assertEqual(pkg, "com.garena.game.kgvn")
        self.assertEqual(act, "com.garena.game.kgtw.SGameActivity")

    def test_parse_screen_and_battery(self) -> None:
        self.assertFalse(parse_screen_awake("  mWakefulness=Asleep\n  Display Power: state=OFF\n"))
        self.assertTrue(parse_screen_awake("  mWakefulness=Awake\n  Display Power: state=ON\n"))
        self.assertEqual(parse_battery_level("  level: 83\n  scale: 100\n"), 83)

    def test_parse_dumpsys_game(self) -> None:
        raw = (
            "*Dump GameManagerService*\n\n"
            " No intervention found for package com.vng.pubgmobile\n"
            " No intervention found for package com.tencent.igfit\n"
            "[Name:com.garena.game.kgvn Modes: {}]\n"
        )
        self.assertEqual(
            parse_dumpsys_game(raw),
            {"com.vng.pubgmobile", "com.tencent.igfit", "com.garena.game.kgvn"},
        )

    def test_adb_client_handles_subprocess_timeout_gracefully(self) -> None:
        with patch("core.adb_client.find_adb_executable", return_value="adb"), patch(
            "core.adb_client.subprocess.run", side_effect=subprocess.TimeoutExpired(["adb"], 5.0)
        ):
            client = AdbClient(adb_path="adb", phone_ip="192.168.100.71")
            self.assertIsNone(client.ensure_connected())
            self.assertIsNone(client.get_device_snapshot())

    def test_wifi_mode_prefers_wifi_serial_and_skips_usb(self) -> None:
        dev_out = (
            "List of devices attached\n"
            "10AEBK1AH1001AJ        device model:V2426A\n"
            "192.168.100.245:40787  device model:V2426A\n"
        ).encode("utf-8")
        with patch("core.adb_client.find_adb_executable", return_value="adb"), patch(
            "core.adb_client.subprocess.run",
            return_value=subprocess.CompletedProcess(["adb"], 0, stdout=dev_out, stderr=b""),
        ):
            client_wifi = AdbClient(adb_path="adb", connection_mode="wifi")
            self.assertEqual(client_wifi.ensure_connected(), "192.168.100.245:40787")
            client_auto = AdbClient(adb_path="adb", connection_mode="auto")
            self.assertEqual(client_auto.ensure_connected(), "10AEBK1AH1001AJ")

    def test_adb_client_passes_no_window_flag_on_windows(self) -> None:
        with patch("core.adb_client.find_adb_executable", return_value="adb"), patch(
            "core.adb_client.sys.platform", "win32"
        ), patch(
            "core.adb_client.subprocess.run",
            return_value=subprocess.CompletedProcess(["adb"], 0, stdout=b"List of devices attached\n", stderr=b""),
        ) as mock_run:
            client = AdbClient(adb_path="adb")
            client.ensure_connected()
            expected_flag = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self.assertEqual(mock_run.call_args.kwargs.get("creationflags"), expected_flag)


class MetadataResolverTests(unittest.TestCase):
    def test_custom_override_and_unmapped_game(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            games_file = tmp_path / "games.json"
            games_file.write_text(
                json.dumps(
                    {
                        "com.vng.pubgmobile": {
                            "name": "PUBG Mobile VN",
                            "detector": "pubg_mobile",
                            "profile": "pubg_mobile",
                            "image": "https://example.com/pubg.png",
                            "play_store_id": "",
                        }
                    }
                ),
                encoding="utf-8",
            )
            registry = GameRegistry(games_file)
            resolver = MetadataResolver(registry, auto_detect_games=True, cache_dir=tmp_path / "cache")
            resolver._fetch_play_store = MagicMock(return_value=None)  # type: ignore[method-assign]

            pubg = resolver.resolve("com.vng.pubgmobile")
            self.assertTrue(pubg.is_game)
            self.assertEqual(pubg.name, "PUBG Mobile VN")
            self.assertEqual(pubg.detector, "pubg_mobile")
            self.assertEqual(pubg.icon_url, "https://example.com/pubg.png")

            sideload = resolver.resolve("com.cn.mystery_game", {"com.cn.mystery_game"})
            self.assertTrue(sideload.is_game)
            self.assertEqual(sideload.detector, "generic")
            self.assertTrue((tmp_path / "cache" / "unmapped_games.json").exists())

            nongame = resolver.resolve("com.zing.zalo", {"com.cn.mystery_game"})
            self.assertFalse(nongame.is_game)


class VisionAndDetectorTests(unittest.TestCase):
    def test_crop_roi_and_fuzzy_match(self) -> None:
        img = np.zeros((100, 200, 3), dtype=np.uint8)
        crop = crop_roi(img, [0.1, 0.2, 0.5, 0.8])
        self.assertEqual(crop.shape, (60, 80, 3))

        maps = {"Erangel": ["erangel"], "Livik": ["livik"], "Rondo": ["rondo"]}
        self.assertEqual(fuzzy_match_dict("Erangél - Chế độ Chủ đề", maps), "Erangel")
        modes = {"Đấu Hạng": ["đấu hạng"]}
        self.assertEqual(fuzzy_match_dict("Dáu Hang", modes), "Đấu Hạng")
        # Short team aliases ("đơn"/"đôi") must not false-match inside "Rondo" or "Bay Dor"
        team_aliases = {"Solo": ["solo", "đơn"], "Duo": ["duo", "đôi"], "Squad": ["squad", "đội"]}
        self.assertIsNone(fuzzy_match_dict("Tät Lap Bay Dor TPP 44 Rondo", team_aliases, score_cutoff=80.0))
        # Short 3-char OCR snippets ("Tao") must not false-match long mode aliases ("Đấu Đỉnh Cao")
        self.assertIsNone(fuzzy_match_dict("Tao", {"Đấu Đỉnh Cao": ["đấu đỉnh cao", "đỉnh cao"]}, score_cutoff=80.0))

    def test_extract_rank_from_text(self) -> None:
        ranks = [
            {"name": "Bạch Kim", "aliases": ["bạch kim", "b.kim", "bkim"]},
            {"name": "Tinh Anh", "aliases": ["tinh anh", "t.anh"]},
            {"name": "Cao Thủ", "aliases": ["cao thủ"]},
            {"name": "Kim Cương", "aliases": ["kim cương", "k.cương", "k.cuong"]},
        ]
        self.assertEqual(extract_rank_from_text("Cao Thủ 25★", ranks), "Cao Thủ 25★")
        self.assertEqual(extract_rank_from_text("Cao Thù 25", ranks), "Cao Thủ 25★")
        self.assertEqual(extract_rank_from_text("Hoàng - NoN B.KimV *5", ranks), "Bạch Kim V • 5★")
        self.assertEqual(extract_rank_from_text("Hoàng · NoN B.KimV +5", ranks), "Bạch Kim V • 5★")
        self.assertEqual(extract_rank_from_text("B.KimV5 VION", ranks), "Bạch Kim V • 5★")
        self.assertEqual(extract_rank_from_text("K.CươngIII 2", ranks), "Kim Cương III • 2★")
        self.assertEqual(extract_rank_from_text("Tinh Anh II 4 sao", ranks), "Tinh Anh II • 4★")
        self.assertEqual(extract_rank_from_text("Kim Cương III", ranks), "Kim Cương III")

    def test_trim_black_letterbox_and_scrcpy_window_filter(self) -> None:
        canvas = np.zeros((100, 200, 3), dtype=np.uint8)
        canvas[10:90, 20:180] = 120
        trimmed = trim_black_letterbox(canvas)
        self.assertEqual(trimmed.shape, (80, 160, 3))

        big = np.zeros((1260, 2800, 3), dtype=np.uint8)
        scaled = normalize_frame_for_vision(big, max_width=1280)
        assert scaled is not None
        self.assertEqual(scaled.shape, (576, 1280, 3))

        frame_a = np.full((360, 640, 3), 50, dtype=np.uint8)
        frame_b = frame_a.copy()
        sig_a = compute_frame_signature(frame_a)
        sig_b = compute_frame_signature(frame_b)
        self.assertFalse(frames_changed(sig_a, sig_b))
        frame_b[200:260, 200:320] = 220
        sig_b2 = compute_frame_signature(frame_b)
        self.assertTrue(frames_changed(sig_a, sig_b2))

        self.assertFalse(
            is_valid_scrcpy_window_candidate(
                "ConsoleWindowClass",
                r"C:\Users\Admin\Downloads\scrcpy.exe",
                r"C:\Users\Admin\Downloads\scrcpy.exe",
            )
        )
        self.assertFalse(
            is_valid_scrcpy_window_candidate(
                "CASCADIA_HOSTING_WINDOW_CLASS",
                "scrcpy",
                r"C:\Windows\System32\WindowsTerminal.exe",
            )
        )
        self.assertTrue(
            is_valid_scrcpy_window_candidate(
                "SDL_app",
                "V2426A",
                r"C:\Users\Admin\Downloads\scrcpy-win64-v5.0.1\scrcpy-win64-v5.0.1\scrcpy.exe",
            )
        )

    def test_pubg_detector_state_machine_locks_map_into_match(self) -> None:
        fake_vision = MagicMock()
        fake_vision.match_template.return_value = 0.0
        detector = PubgMobileDetector(vision=fake_vision, profile_name="pubg_mobile")
        meta = GameMetadata(package="com.vng.pubgmobile", name="PUBG Mobile VN", is_game=True, detector="pubg_mobile")
        frame = np.zeros((1260, 2800, 3), dtype=np.uint8)

        # Frame 1: Lobby with Erangel + Themed + Squad
        fake_vision.read_text.side_effect = [
            "BẮT ĐẦU",               # lobby_start_btn
        ]
        fake_vision.read_lines.return_value = [("Erangel Chủ đề Squad", 0.9)]
        out1 = detector.analyze(frame, meta)
        self.assertEqual(detector.scene, "LOBBY")
        self.assertIn("In Lobby", out1.state)
        self.assertIn("Erangel (Event)", out1.state)
        self.assertIn("Squad", out1.state)

        # Frame 2: In-match HUD detected, map info locked from lobby/loading
        fake_vision.read_text.side_effect = [
            "",          # lobby_start_btn miss
            "",          # mode_select_sidebar default miss
            "",          # mode_select_sidebar bright miss
            "",          # match_settings_header miss
            "Số Người Chơi 96",  # match_alive hit
            "",          # match_map_watermark bright
            "",          # match_map_watermark default
        ]
        fake_vision.read_lines.return_value = [
            ("Player1", 0.9),
            ("Player2", 0.9),
            ("Player3", 0.9),
            ("Player4", 0.9),
        ]
        out2 = detector.analyze(frame, meta)
        self.assertEqual(detector.scene, "IN_MATCH")
        self.assertTrue(out2.reset_timer)
        self.assertIn("In Match", out2.state)
        self.assertIn("Erangel (Event)", out2.state)
        self.assertIn("Squad 4/4", out2.state)

    def test_pubg_detector_parses_real_vn_lobby_ocr(self) -> None:
        fake_vision = MagicMock()
        fake_vision.match_template.return_value = 0.0
        detector = PubgMobileDetector(vision=fake_vision, profile_name="pubg_mobile")
        meta = GameMetadata(package="com.vng.pubgmobile", name="PUBG Mobile VN", is_game=True, detector="pubg_mobile")
        frame = np.zeros((460, 1024, 3), dtype=np.uint8)

        fake_vision.read_text.return_value = "BÁT DÀU"
        fake_vision.read_lines.return_value = [
            ("Tät Lap Bay Dor TPP", 0.82),
            ("44", 0.87),
            ("Cà Din - Khöng Xép Hang /R", 0.87),
            ("Rondo", 0.97),
        ]
        out = detector.analyze(frame, meta)
        self.assertEqual(detector.scene, "LOBBY")
        self.assertEqual(out.state, "In Lobby • Classic - Rondo - Unranked • Squad • TPP")

        # Regression: "Tắt Lấp Đầy Đội | TPP4\nC Din - Xép Hang | Erangel" must detect Squad (4), not Duo!
        det2 = PubgMobileDetector(vision=fake_vision, profile_name="pubg_mobile")
        fake_vision.read_lines.return_value = [
            ("Tát Láp Dy Doi | TPP4", 0.90),
            ("C Din - Xp Hang | Erangel", 0.92),
        ]
        out_live = det2.analyze(frame, meta)
        self.assertEqual(det2.team_mode, "Squad")
        self.assertEqual(det2.max_team_size, 4)
        self.assertEqual(det2.play_mode, "Classic")
        self.assertEqual(det2.perspective, "TPP")
        self.assertEqual(out_live.state, "In Lobby • Classic - Erangel - Ranked • Squad • TPP")

        # Matchmaking countdown ("01:18" / "Gần xong rồi!") enters MATCHMAKING; rules popup without % never triggers LOADING
        det3 = PubgMobileDetector(vision=fake_vision, profile_name="pubg_mobile")
        fake_vision.read_text.side_effect = [
            "01:18 Gần xong rồi!",   # lobby_start_btn matchmaking
            "",                      # next frame lobby miss
            "",                      # mode_select default
            "",                      # mode_select bright
            "",                      # match_settings_header
            "",                      # match_alive def
            "",                      # match_alive bri
            "",                      # match_alive_alt def
            "",                      # match_alive_alt bri
            "",                      # match_map_watermark bri
            "",                      # match_map_watermark def
            "",                      # result_action_btn def
            "",                      # result_action_btn bri
            "Erangel Livik Mục Tiêu Đội",  # loading_header false text without Ban Pan or %
            "",                      # loading_header bright
        ]
        fake_vision.read_lines.return_value = [("Tắt Lấp Đầy Đội | TPP 1", 0.9), ("Cổ Điển - Xếp Hạng | Livik", 0.9)]
        out_mm = det3.analyze(frame, meta)
        self.assertEqual(det3.scene, "MATCHMAKING")
        self.assertEqual(det3.team_mode, "Solo")
        self.assertEqual(out_mm.state, "Matchmaking • Classic - Livik - Ranked • Solo • TPP")
        out_rules = det3.analyze(frame, meta)
        self.assertEqual(det3.scene, "MATCHMAKING")  # stays MATCHMAKING, never false-switches to LOADING or WOW
        self.assertIn("Classic - Livik - Ranked", out_rules.state)

    def test_pubg_detector_squad_2_player_stability_and_box_clustering(self) -> None:
        fake_vision = MagicMock()
        fake_vision.match_template.return_value = 0.0
        det = PubgMobileDetector(vision=fake_vision, profile_name="pubg_mobile")
        meta = GameMetadata(package="com.vng.pubgmobile", name="PUBG Mobile VN", is_game=True, detector="pubg_mobile")
        frame = np.zeros((576, 1280, 3), dtype=np.uint8)

        # Lobby: "TPP 2 4" (silhouette icon read as 2 before 4) must stay Squad (4), not Duo (2)!
        fake_vision.read_text.return_value = "BẮT ĐẦU"
        fake_vision.read_lines.return_value = [
            ("Tắt Lấp Đầy Đội | TPP 2 4", 0.90),
            ("Cổ Điển - Xếp Hạng | Erangel", 0.92),
        ]
        out_lobby = det.analyze(frame, meta)
        self.assertEqual(det.team_mode, "Squad")
        self.assertEqual(det.max_team_size, 4)
        self.assertEqual(out_lobby.state, "In Lobby • Classic - Erangel - Ranked • Squad • TPP")

        # Single-frame Lobby OCR glitch reading "TPP 2" must NOT flicker Squad -> Duo
        fake_vision.read_lines.return_value = [
            ("Tắt Lấp Đầy Đội | TPP 2", 0.85),
            ("Cổ Điển - Xếp Hạng | Erangel", 0.92),
        ]
        det.analyze(frame, meta)
        self.assertEqual(det.team_mode, "Squad")

        two_player_boxes = [
            ("Kirito", 0.88, (0.10, 0.477, 0.28, 0.534)),
            ("Hoàng", 0.86, (0.30, 0.480, 0.48, 0.536)),
            ("BanBe99", 0.90, (0.10, 0.591, 0.45, 0.648)),
            ("setotreet", 0.83, (0.00, 0.523, 0.90, 0.864)),
            ("Tu Bông Nhay", 0.92, (0.25, 0.818, 0.85, 0.950)),
            ("18m", 0.99, (0.18, 0.910, 0.35, 0.975)),
        ]
        one_player_boxes = [
            ("Kirito - Hoàng", 0.85, (0.10, 0.477, 0.48, 0.534)),
        ]
        three_player_boxes = [
            ("Kirito - Hoàng", 0.85, (0.10, 0.477, 0.48, 0.534)),
            ("BanBe99", 0.90, (0.10, 0.591, 0.45, 0.648)),
            ("StrayNoise", 0.80, (0.10, 0.700, 0.45, 0.755)),
        ]

        def step_in_match(tm_boxes: list) -> str:
            if det.scene == "IN_MATCH":
                fake_vision.read_text.side_effect = ["Số Người Chơi 88"]
                if det._watermark_settled and ((det._in_match_tick + 1) % 5 != 0):
                    fake_vision.read_boxes.side_effect = [tm_boxes]
                else:
                    fake_vision.read_boxes.side_effect = [
                        [("Siü ThrBäng Gia-Erangel- Xép Hang", 0.85, (0.2, 0.3, 0.95, 0.9))],
                        tm_boxes,
                    ]
            else:
                fake_vision.read_text.side_effect = [
                    "",  # lobby_start_btn
                    "",  # mode_select default
                    "",  # mode_select bright
                    "",  # match_settings_header
                    "Số Người Chơi 88",  # match_alive
                ]
                fake_vision.read_boxes.side_effect = [
                    [("Siü ThrBäng Gia-Erangel- Xép Hang", 0.85, (0.2, 0.3, 0.95, 0.9))],
                    tm_boxes,
                ]
            return det.analyze(frame, meta).state

        # First match frame -> immediately Squad 2/4 + Arctic Chronicles
        s1 = step_in_match(two_player_boxes)
        self.assertEqual(s1, "In Match • Classic - Erangel (Arctic Chronicles) - Ranked • Squad 2/4 • TPP")

        # 3 transient occlusion frames where only 1 player is readable must NOT drop to 1/4!
        for _ in range(3):
            self.assertIn("Squad 2/4", step_in_match(one_player_boxes))

        # 1 transient noise spike to 3 must NOT jump to 3/4!
        self.assertIn("Squad 2/4", step_in_match(three_player_boxes))

        # 5 more clean frames lock 2/4 (total 6 observations); then even 5 occlusion frames stay 2/4!
        for _ in range(5):
            self.assertIn("Squad 2/4", step_in_match(two_player_boxes))
        self.assertTrue(det._team_count_locked)
        self.assertTrue(det.is_settled_in_match)
        for _ in range(5):
            self.assertIn("Squad 2/4", step_in_match(one_player_boxes))

    def test_pubg_detector_event_map_names_reset_and_daytime_utc_guard(self) -> None:
        fake_vision = MagicMock()
        fake_vision.match_template.return_value = 0.0
        det = PubgMobileDetector(vision=fake_vision, profile_name="pubg_mobile")
        meta = GameMetadata(package="com.vng.pubgmobile", name="PUBG Mobile VN", is_game=True, detector="pubg_mobile")
        frame = np.zeros((576, 1280, 3), dtype=np.uint8)

        # Match 1: Event Erangel ("Arctic Chronicles" from VN OCR "Sö ThiBäng Gid") with adjacent icon noise "IL"
        fake_vision.read_text.side_effect = [
            "4.7.0.21770 2026-11-19 05:45",  # Daytime UTC bar must NOT trigger Lobby!
            "",
            "",
            "Còn 92 Hạ Gục 0",
        ]
        fake_vision.read_boxes.side_effect = [
            [("IL", 0.60, (0.1, 0.1, 0.2, 0.3)), ("Sö ThiBäng Gid-Erangel- Xép Hang", 0.87, (0.2, 0.5, 0.98, 0.95))],
            [("Kirito", 0.85, (0.1, 0.48, 0.45, 0.54)), ("DongDoi", 0.85, (0.1, 0.59, 0.45, 0.65))],
        ]
        out1 = det.analyze(frame, meta)
        self.assertEqual(det.scene, "IN_MATCH")
        self.assertEqual(det.event_name, "Arctic Chronicles")
        self.assertEqual(out1.large_text, "Erangel - Arctic Chronicles")
        self.assertIn("Erangel (Arctic Chronicles)", out1.state)

        # Return to Lobby & switch to Nusa Unranked -> event MUST clear
        fake_vision.read_text.side_effect = [
            "",          # match_alive default
            "",          # match_alive bright
            "",          # match_alive_alt default
            "",          # match_alive_alt bright
            "",          # match_countdown
            "",          # match_assemble
            "",          # result_action_btn default
            "",          # result_action_btn bright
            "",          # result_header
            "",          # loading_header default
            "",          # loading_header bright
            "BẮT ĐẦU",   # lobby_start_btn hit
        ]
        fake_vision.read_boxes.side_effect = None
        fake_vision.read_boxes.return_value = []
        fake_vision.read_lines.return_value = [
            ("Tắt Lấp Đầy Đội | TPP 4", 0.90),
            ("Cổ Điển - Không Xếp Hạng | Nusa", 0.92),
        ]
        out_nusa = det.analyze(frame, meta)
        self.assertEqual(det.scene, "LOBBY")
        self.assertEqual(det.event_name, "")
        self.assertFalse(det.is_themed_event)
        self.assertEqual(out_nusa.state, "In Lobby • Classic - Nusa - Unranked • Squad • TPP")

        # Switch play mode in Lobby from Classic -> Arena -> play_mode MUST update!
        fake_vision.read_text.side_effect = None
        fake_vision.read_text.return_value = "BẮT ĐẦU"
        fake_vision.read_lines.return_value = [
            ("Tắt Lấp Đầy Đội | TPP 4", 0.90),
            ("Đấu Trường | Kho Vũ Khí", 0.90),
        ]
        out_arena = det.analyze(frame, meta)
        self.assertEqual(det.play_mode, "Arena")
        self.assertIn("Arena (TDM)", out_arena.state)

        # Future unlisted themed event watermark -> dynamically extracted!
        det_future = PubgMobileDetector(vision=fake_vision, profile_name="pubg_mobile")
        fake_vision.read_text.side_effect = ["", "", "", "Số Người Chơi 100"]
        fake_vision.read_boxes.side_effect = [
            [("Dragon Realm - Erangel - Ranked", 0.90, (0.15, 0.5, 0.98, 0.95))],
            [],
        ]
        out_future = det_future.analyze(frame, meta)
        self.assertEqual(det_future.event_name, "Dragon Realm")
        self.assertIn("Erangel (Dragon Realm)", out_future.state)

        # Non-event watermark (2 frames on a new unsettled match) clears stale event cleanly
        det_future._watermark_settled = False
        for _ in range(2):
            fake_vision.read_text.side_effect = ["Còn 52 Hạ Gục 0"]
            fake_vision.read_boxes.side_effect = [
                [("Livik - Xếp Hạng", 0.94, (0.6, 0.5, 0.98, 0.95))],
                [],
            ]
            out_clean = det_future.analyze(frame, meta)
        self.assertEqual(det_future.event_name, "")
        self.assertFalse(det_future.is_themed_event)
        self.assertNotIn("Dragon Realm", out_clean.state)
        self.assertIn("Livik - Ranked", out_clean.state)

    def test_pubg_detector_full_8_stage_lifecycle_en_and_vi(self) -> None:
        """Verify all 8 lifecycle stages: Launching -> Lobby -> Mode Select -> Matchmaking -> Load Match -> In Match -> Results -> Return Lobby."""
        frame = np.zeros((432, 960, 3), dtype=np.uint8)
        meta = GameMetadata(package="com.vng.pubgmobile", name="PUBG Mobile VN", is_game=True, detector="pubg_mobile")

        def make_vision(roi_map: dict[tuple[int, int], str], lines: list[tuple[str, float]] | None = None):
            v = MagicMock()
            v.match_template.return_value = 0.0
            v.read_lines.return_value = lines or []
            v.read_boxes.return_value = []

            def _read_text(crop, preprocess_mode="default"):
                h, w = crop.shape[:2]
                return roi_map.get((h, w), "")

            v.read_text.side_effect = _read_text
            return v

        def roi_shape(det: PubgMobileDetector, key: str) -> tuple[int, int]:
            c = crop_roi(frame, det.get_roi(key))  # type: ignore[arg-type]
            return c.shape[:2]

        det = PubgMobileDetector(vision=None, profile_name="pubg_mobile", language="en")

        # 1) LAUNCHING (Splash screen -> boot % bar without Ban Pan stays LAUNCHING)
        det.vision = make_vision({roi_shape(det, "launch_splash"): "VNGGAMES LIGHTSPEED Starting PUBG MOBILE..."})
        self.assertEqual(det.analyze(frame, meta).state, "Launching Game")
        self.assertEqual(det.scene, "LAUNCHING")
        det.language = "vi"
        self.assertEqual(det._format_state(""), "Đang vào game")
        det.language = "en"

        det.vision = make_vision({roi_shape(det, "loading_header"): "48% 17/11/2026 13:20 (UTC+0)"})
        self.assertEqual(det.analyze(frame, meta).state, "Launching Game")
        self.assertEqual(det.scene, "LAUNCHING")

        # 2) LOBBY
        det.vision = make_vision(
            {roi_shape(det, "lobby_start_btn"): "BẮT ĐẦU"},
            lines=[("Tắt Lấp Đầy Đội | TPP 4", 0.90), ("Cổ Điển - Không Xếp Hạng | Nusa", 0.92)],
        )
        self.assertEqual(det.analyze(frame, meta).state, "In Lobby • Classic - Nusa - Unranked • Squad • TPP")
        self.assertEqual(det.scene, "LOBBY")

        # 3) MODE_SELECT (clean, without stale map)
        det.vision = make_vision({roi_shape(det, "mode_select_sidebar"): "Xếp Hạng Không Xếp Hạng"})
        self.assertEqual(det.analyze(frame, meta).state, "Selecting Map")
        self.assertEqual(det.scene, "MODE_SELECT")
        det.language = "vi"
        self.assertEqual(det._format_state(""), "Đang chọn map")
        det.language = "en"

        # 4) MATCHMAKING
        det.vision = make_vision(
            {roi_shape(det, "lobby_start_btn"): "00:05 ĐANG GHÉP TRẬN"},
            lines=[("Tắt Lấp Đầy Đội | TPP 4", 0.90), ("Cổ Điển - Không Xếp Hạng | Nusa", 0.92)],
        )
        self.assertEqual(det.analyze(frame, meta).state, "Matchmaking • Classic - Nusa - Unranked • Squad • TPP")
        self.assertEqual(det.scene, "MATCHMAKING")
        det.language = "vi"
        self.assertEqual(det._format_state(""), "Đang tìm trận • Cổ Điển - Nusa - Không Xếp Hạng • Squad • TPP")
        det.language = "en"

        # 5) LOADING_MATCH (Ban Pan 3.0 + %)
        det.vision = make_vision(
            {roi_shape(det, "loading_header"): "50% 17/11/2026 13:22 (UTC+0) Hệ Thống An Ninh Ban Pan 3.0 đang quét"}
        )
        self.assertEqual(det.analyze(frame, meta).state, "Loading Match • Classic - Nusa - Unranked • Squad • TPP")
        self.assertEqual(det.scene, "LOADING_MATCH")
        det.language = "vi"
        self.assertEqual(det._format_state(""), "Đang load vào trận • Cổ Điển - Nusa - Không Xếp Hạng • Squad • TPP")
        det.language = "en"

        # 6) IN_MATCH (Spawn Island countdown immediately triggers IN_MATCH)
        det.vision = make_vision({roi_shape(det, "match_countdown"): "Trận chiến bắt đầu sau 20 giây"})
        out_match = det.analyze(frame, meta)
        self.assertEqual(det.scene, "IN_MATCH")
        self.assertTrue(out_match.reset_timer)
        self.assertEqual(out_match.state, "In Match • Classic - Nusa - Unranked • Squad • TPP")

        # 7) MATCH_RESULTS (Victory #1 + Tiếp Tục)
        det.vision = make_vision(
            {
                roi_shape(det, "result_action_btn"): "Tiếp Tục",
                roi_shape(det, "result_header"): "#1 Winner Winner Chicken Dinner!",
            }
        )
        self.assertEqual(det.analyze(frame, meta).state, "Match Results (#1) • Classic - Nusa - Unranked • Squad • TPP")
        self.assertEqual(det.scene, "MATCH_RESULTS")
        det.language = "vi"
        self.assertEqual(det._format_state(""), "Tổng kết trận (#1) • Cổ Điển - Nusa - Không Xếp Hạng • Squad • TPP")
        det.language = "en"

        # 8) RETURNING_LOBBY (% bar WITHOUT Ban Pan after MATCH_RESULTS)
        det.vision = make_vision({roi_shape(det, "loading_header"): "50% 17/11/2026 13:32 (UTC+0)"})
        self.assertEqual(det.analyze(frame, meta).state, "Returning to Lobby")
        self.assertEqual(det.scene, "RETURNING_LOBBY")
        det.language = "vi"
        self.assertEqual(det._format_state(""), "Đang load ra sảnh")
        det.language = "en"

        # 9) Guard: Long rules popup paragraph must NEVER false-trigger LOADING_MATCH
        det.vision = make_vision(
            {
                roi_shape(det, "loading_header"): (
                    "Nếu bạn chuẩn bị thăng hạng ở chế độ khác TPP Squad, điểm Trận Thăng Hạng sẽ được lưu lại "
                    "và tính cùng lúc vào lần tiếp theo bạn chơi một trận thông thường trong đúng chế độ đó."
                )
            }
        )
        det.analyze(frame, meta)
        self.assertEqual(det.scene, "RETURNING_LOBBY")

    def test_non_pubg_games_use_generic_playing_only(self) -> None:
        aov_meta = GameMetadata(package="com.garena.game.kgvn", name="Arena of Valor", is_game=True, detector="moba")
        codm_meta = GameMetadata(package="com.vng.codmvn", name="Call of Duty: Mobile", is_game=True, detector="codm")
        pubg_meta = GameMetadata(package="com.vng.pubgmobile", name="PUBG Mobile VN", is_game=True, detector="pubg_mobile")

        det_aov = create_detector(aov_meta, vision=None)
        det_codm = create_detector(codm_meta, vision=None)
        det_pubg = create_detector(pubg_meta, vision=None)

        self.assertIsInstance(det_aov, GenericGameDetector)
        self.assertIsInstance(det_codm, GenericGameDetector)
        self.assertIsInstance(det_pubg, PubgMobileDetector)
        self.assertEqual(det_aov.analyze(None, aov_meta).state, "Playing")
        self.assertEqual(det_codm.analyze(None, codm_meta, device_tag="V2426A • 85%").state, "Playing • V2426A • 85%")

    def test_moba_detector_caches_rank_into_match(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_vision = MagicMock()
            fake_vision.match_template.return_value = 0.0
            fake_vision.match_best_template_in_dir.return_value = (None, 0.0)
            detector = MobaDetector(vision=fake_vision, profile_name="lien_quan", cache_dir=Path(tmp))
            meta = GameMetadata(package="com.garena.game.kgvn", name="Liên Quân Mobile", is_game=True, detector="moba")
            frame = np.zeros((1260, 2800, 3), dtype=np.uint8)

            # Frame 1: Rank Lobby -> _detect_lobby checks header (read_lines) then btn (read_text) then rank_text
            fake_vision.read_lines.side_effect = [
                [("Đấu Hạng", 0.95)],
            ]
            fake_vision.read_text.side_effect = [
                "Sẵn sàng",      # lobby_start_btn
                "Cao Thủ 28★",   # rank_text
            ]
            out1 = detector.analyze(frame, meta)
            self.assertEqual(out1.state, "Ở sảnh • Đấu Hạng (Cao Thủ 28★)")

            # Frame 2: In-match -> _detect_lobby misses (bright + default), _detect_match hits
            fake_vision.read_lines.side_effect = [[], []]
            fake_vision.read_text.side_effect = [
                "",              # lobby_start_btn miss
                "12 - 9",        # match_scoreboard hit
            ]
            out2 = detector.analyze(frame, meta)
            self.assertEqual(out2.state, "Đấu Hạng (Cao Thủ 28★) • Đang trong trận")

            # Frame 3: Switch to Đấu tổ hợp (Casual 5v5) -> shows Đấu Thường 5v5 without rank!
            fake_vision.read_lines.side_effect = [[("Däu tó hop", 0.90)]]
            fake_vision.read_text.side_effect = [
                "Sẵn sàng",      # lobby_start_btn hit
                "",              # rank_text default
                "",              # rank_text bright_text
            ]
            out3 = detector.analyze(frame, meta)
            self.assertEqual(out3.state, "Ở sảnh • Đấu Thường 5v5")

            # Frame 4: Unlisted rotating mode read dynamically without static config!
            fake_vision.read_lines.side_effect = [[("Đấu Bóng Đá 4v4", 0.91)]]
            fake_vision.read_text.side_effect = [
                "Sẵn sàng",      # lobby_start_btn hit
                "",              # rank_text default
                "",              # rank_text bright_text
            ]
            out4 = detector.analyze(frame, meta)
            self.assertEqual(out4.state, "Ở sảnh • Đấu Bóng Đá 4v4")

    def test_pubg_detector_dynamic_unlisted_mode_and_learn_signature(self) -> None:
        fake_vision = MagicMock()
        fake_vision.match_template.return_value = 0.0
        detector = PubgMobileDetector(vision=fake_vision, profile_name="pubg_mobile")
        meta = GameMetadata(package="com.vng.pubgmobile", name="PUBG Mobile VN", is_game=True, detector="pubg_mobile")
        frame = np.zeros((460, 1024, 3), dtype=np.uint8)

        fake_vision.read_text.return_value = "BẮT ĐẦU"
        fake_vision.read_lines.return_value = [
            ("Tắt Lập Đầy Đội TPP", 0.9),
            ("4", 0.99),
            ("Không Xếp Hạng | Payload 3.0", 0.92),
        ]
        out = detector.analyze(frame, meta)
        self.assertIn("Payload 3.0", out.state)

        frame2 = frame.copy()
        frame2[0:40, 0:200] = 255
        self.assertFalse(frames_differ(compute_ui_signature(frame), compute_ui_signature(frame)))
        self.assertTrue(frames_differ(compute_ui_signature(frame), compute_ui_signature(frame2)))

    def test_codm_detector_mp_br_and_home(self) -> None:
        fake_vision = MagicMock()
        detector = CodmDetector(vision=fake_vision, profile_name="codm")
        meta = GameMetadata(package="com.vng.codmvn", name="Call of Duty: Mobile VN", is_game=True, detector="codm")
        frame = np.zeros((414, 920, 3), dtype=np.uint8)

        # Home screen
        fake_vision.read_text.side_effect = ["CrisDevil222 Lv.162", ""]
        self.assertEqual(detector.analyze(frame, meta).state, "Ở sảnh chính")

        # Multiplayer Ranked lobby
        fake_vision.read_text.side_effect = [
            "MULTIPLAYER",
            "BẮT ĐẦU",
            "HẠNG - CHỌN NHIỀU (4/6)",
            "HẠNG / Cổ Điển",
        ]
        self.assertEqual(detector.analyze(frame, meta).state, "Ở sảnh • Multiplayer • Đấu Hạng")

        # BR Verdansk FPP Ranked lobby
        fake_vision.read_text.side_effect = [
            "ĐẤU BR",
            "BẮT ĐẦU",
            "HẠNG - SINH TỒN THUẦN TÚY - FPP",
            "VERDANSK",
        ]
        self.assertEqual(
            detector.analyze(frame, meta).state,
            "Ở sảnh • Battle Royale • Verdansk • Đấu Hạng • Sinh tồn thuần túy • FPP",
        )


class SessionControllerTests(unittest.TestCase):
    def test_grace_period_preserves_timer_and_clears_after_expiry(self) -> None:
        cfg = AppConfig(
            client_id="123456",
            grace_period_sec=30.0,
            ignore_packages=["com.android.systemui"],
        )
        cfg.vision.enabled = False

        adb = MagicMock()
        adb.get_installed_game_packages.return_value = {"com.vng.pubgmobile"}
        presence = MagicMock()

        with tempfile.TemporaryDirectory() as tmp:
            games_file = Path(tmp) / "games.json"
            games_file.write_text(
                json.dumps({"com.vng.pubgmobile": {"name": "PUBG Mobile VN", "detector": "generic"}}),
                encoding="utf-8",
            )
            resolver = MetadataResolver(GameRegistry(games_file), auto_detect_games=False, cache_dir=Path(tmp))
            ctrl = RpcSessionController(cfg, adb, resolver, presence, vision=None, logger=lambda _: None)

            # t=100: Game active
            adb.get_device_snapshot.return_value = DeviceSnapshot("dev1", True, "com.vng.pubgmobile", "Main", 90, "V2426A")
            ctrl.tick(now=100.0)
            self.assertEqual(ctrl.session_start_ts, 100.0)
            presence.update.assert_called_once()

            # t=110: SystemUI notification shade -> ignored completely
            adb.get_device_snapshot.return_value = DeviceSnapshot("dev1", True, "com.android.systemui", "Shade", 90, "V2426A")
            ctrl.tick(now=110.0)
            self.assertIsNone(ctrl.away_since_ts)
            presence.clear.assert_not_called()

            # t=120: Briefly open Chrome (starts grace period)
            adb.get_device_snapshot.return_value = DeviceSnapshot("dev1", True, "com.android.chrome", "Main", 90, "V2426A")
            ctrl.tick(now=120.0)
            self.assertEqual(ctrl.away_since_ts, 120.0)
            presence.clear.assert_not_called()

            # t=135: Return to PUBG within 30s grace -> session_start_ts stays 100.0!
            adb.get_device_snapshot.return_value = DeviceSnapshot("dev1", True, "com.vng.pubgmobile", "Main", 89, "V2426A")
            ctrl.tick(now=135.0)
            self.assertEqual(ctrl.session_start_ts, 100.0)
            self.assertIsNone(ctrl.away_since_ts)

            # t=200..231: Switch away >= 30s -> clears RPC
            adb.get_device_snapshot.return_value = DeviceSnapshot("dev1", True, "com.bbk.launcher2", "Home", 88, "V2426A")
            ctrl.tick(now=200.0)
            ctrl.tick(now=231.0)
            presence.clear.assert_called_once()
            self.assertIsNone(ctrl.active_package)

    def test_session_skips_redundant_ocr_on_identical_frame(self) -> None:
        cfg = AppConfig(client_id="123456", grace_period_sec=30.0)
        cfg.vision.enabled = True
        cfg.vision.interval_sec = 1.0

        adb = MagicMock()
        adb.get_installed_game_packages.return_value = {"com.vng.pubgmobile"}
        adb.get_device_snapshot.return_value = DeviceSnapshot("dev1", True, "com.vng.pubgmobile", "Main", 85, "V2426A")
        grabber = MagicMock()
        static_frame = np.full((460, 1024, 3), 42, dtype=np.uint8)
        grabber.capture.return_value = static_frame
        presence = MagicMock()
        vision = MagicMock()
        vision.read_text.return_value = "BẮT ĐẦU"
        vision.read_lines.return_value = [("Erangel Squad TPP", 0.9)]
        vision.match_template.return_value = 0.0

        with tempfile.TemporaryDirectory() as tmp:
            games_file = Path(tmp) / "games.json"
            games_file.write_text(
                json.dumps({"com.vng.pubgmobile": {"name": "PUBG Mobile VN", "detector": "pubg_mobile", "profile": "pubg_mobile"}}),
                encoding="utf-8",
            )
            resolver = MetadataResolver(GameRegistry(games_file), auto_detect_games=False, cache_dir=Path(tmp))
            ctrl = RpcSessionController(
                cfg,
                adb,
                resolver,
                presence,
                vision=vision,
                screen_grabber=grabber,
                logger=lambda _: None,
            )
            ctrl.tick(now=100.0)
            calls_after_first = vision.read_text.call_count
            ctrl.tick(now=102.0)  # identical frame -> skips OCR cleanly
            self.assertEqual(vision.read_text.call_count, calls_after_first)
            grabber.stop_managed.assert_not_called()

    def test_resolve_resource_path_prefers_base_over_resource_dir(self) -> None:
        with tempfile.TemporaryDirectory() as base_tmp, tempfile.TemporaryDirectory() as res_tmp:
            base_dir = Path(base_tmp)
            res_dir = Path(res_tmp)
            (res_dir / "profiles").mkdir(parents=True, exist_ok=True)
            (res_dir / "profiles" / "pubg_mobile.json").write_text('{"from":"bundle"}', encoding="utf-8")
            (res_dir / "config.example.json").write_text('{"client_id":"YOUR-CLIENT-ID"}', encoding="utf-8")

            with patch("core.config.BASE_DIR", base_dir), patch("core.config.RESOURCE_DIR", res_dir):
                resolved = resolve_resource_path("profiles/pubg_mobile.json")
                self.assertEqual(resolved, res_dir / "profiles" / "pubg_mobile.json")

                (base_dir / "profiles").mkdir(parents=True, exist_ok=True)
                override_file = base_dir / "profiles" / "pubg_mobile.json"
                override_file.write_text('{"from":"user"}', encoding="utf-8")
                self.assertEqual(resolve_resource_path("profiles/pubg_mobile.json"), override_file)

                created = ensure_user_config_exists()
                self.assertTrue(created.exists())
                self.assertIn("YOUR-CLIENT-ID", created.read_text(encoding="utf-8"))

    def test_save_and_load_config_and_brand_icon(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.json"
            cfg = AppConfig()
            cfg.connection_mode = "wifi"
            cfg.vision.scrcpy.hidden = True
            save_config(cfg, cfg_file)

            reloaded = load_config(cfg_file)
            self.assertEqual(reloaded.client_id, DEFAULT_CLIENT_ID)
            self.assertEqual(reloaded.connection_mode, "wifi")
            self.assertTrue(reloaded.vision.scrcpy.hidden)
            self.assertTrue(reloaded.auto_start_rpc)

            ico_path = ensure_ico_file(Path(tmp) / "app_icon.ico")
            self.assertTrue(ico_path.is_file())
            self.assertEqual(create_brand_icon_image(64).size, (64, 64))

    def test_performance_presets_adaptive_polling_and_updater(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.json"
            cfg = AppConfig()
            apply_performance_preset(cfg, "eco")
            self.assertEqual(cfg.performance.ocr_threads, 1)
            self.assertEqual(cfg.vision.scrcpy.max_fps, 1)
            self.assertEqual(cfg.vision.scrcpy.max_size, 800)
            self.assertEqual(cfg.performance.in_match_vision_interval_sec, 8.0)

            save_config(cfg, cfg_file)
            loaded = load_config(cfg_file)
            self.assertEqual(loaded.performance.preset, "eco")
            self.assertEqual(loaded.performance.ocr_threads, 1)
            self.assertEqual(loaded.vision.scrcpy.bitrate, "1M")

            # Idle sleep backs off when disconnected, snaps back when screen is ON
            adb = MagicMock()
            adb.get_installed_game_packages.return_value = set()
            adb.get_device_snapshot.return_value = None
            games_file = Path(tmp) / "games.json"
            games_file.write_text("{}", encoding="utf-8")
            resolver = MetadataResolver(GameRegistry(games_file), auto_detect_games=False, cache_dir=Path(tmp))
            ctrl = RpcSessionController(loaded, adb, resolver, MagicMock(), vision=None, logger=lambda _: None)
            ctrl.tick(now=10.0)
            self.assertEqual(ctrl.recommended_sleep_sec, 5.0)
            adb.get_device_snapshot.return_value = DeviceSnapshot("dev1", True, "com.bbk.launcher2", "Home", 80, "V2426A")
            ctrl.tick(now=15.0)
            self.assertEqual(ctrl.recommended_sleep_sec, 2.5)

        # Semver & updater checks
        self.assertEqual(parse_version("v2.2.0"), (2, 2, 0))
        self.assertTrue(is_newer_version("v2.3.0", "2.2.0"))
        self.assertTrue(is_newer_version("v2.10.0", "2.2.0"))
        self.assertFalse(is_newer_version("v2.2.0", "2.2.0"))
        self.assertFalse(is_newer_version("v2.1.9", "2.2.0"))

        fake_resp = MagicMock()
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.read.return_value = json.dumps(
            {
                "tag_name": "v2.5.0",
                "html_url": "https://github.com/CrisDevil222/Discord-RPC-Android/releases/tag/v2.5.0",
                "body": "Tối ưu CPU siêu nhẹ",
                "assets": [
                    {
                        "name": "Discord-RPC-Android.exe",
                        "url": "https://api.github.com/repos/CrisDevil222/Discord-RPC-Android/releases/assets/123",
                        "browser_download_url": "https://example.com/Discord-RPC-Android.exe",
                        "size": 105_000_000,
                    }
                ],
            }
        ).encode("utf-8")
        with patch("core.updater.resolve_github_token", return_value=("tok123", "gh-cli")), patch(
            "core.updater.urllib.request.urlopen", return_value=fake_resp
        ):
            info = check_for_updates(current_version="2.2.0")
            self.assertTrue(info.is_update_available)
            self.assertEqual(info.latest_version, "2.5.0")
            self.assertEqual(info.asset_name, "Discord-RPC-Android.exe")
            self.assertEqual(info.auth_source, "gh-cli")

        # Self-update detached env sanitizer must strip PyInstaller onefile vars so relaunch never hits deleted _MEI
        dirty_env = {
            "_PYI_APPLICATION_HOME_DIR": r"C:\Users\Admin\AppData\Local\Temp\_MEI000043582",
            "_PYI_ARCHIVE_FILE": r"C:\App\Discord-RPC-Android.exe",
            "_PYI_PARENT_PROCESS_LEVEL": "1",
            "_MEIPASS2": r"C:\Users\Admin\AppData\Local\Temp\_MEI000043582",
            "TCL_LIBRARY": r"C:\Users\Admin\AppData\Local\Temp\_MEI000043582\_tcl_data",
            "PATH": r"C:\Users\Admin\AppData\Local\Temp\_MEI000043582;C:\Windows\System32",
            "USERNAME": "Admin",
        }
        clean_env = _clean_env_for_detached_relaunch(dirty_env)
        self.assertNotIn("_PYI_APPLICATION_HOME_DIR", clean_env)
        self.assertNotIn("_PYI_ARCHIVE_FILE", clean_env)
        self.assertNotIn("_PYI_PARENT_PROCESS_LEVEL", clean_env)
        self.assertNotIn("_MEIPASS2", clean_env)
        self.assertNotIn("TCL_LIBRARY", clean_env)
        self.assertEqual(clean_env["PATH"], r"C:\Windows\System32")
        self.assertEqual(clean_env["USERNAME"], "Admin")

    def test_bilingual_language_switching_garena_name_and_clean_display_migration(self) -> None:
        # 1) games.json uses "Garena Liên Quân Mobile" with generic detector
        registry = GameRegistry(Path(__file__).resolve().parent.parent / "games.json")
        kgvn = registry.get("com.garena.game.kgvn")
        self.assertIsNotNone(kgvn)
        assert kgvn is not None
        self.assertEqual(kgvn["name"], "Garena Liên Quân Mobile")
        self.assertEqual(kgvn["detector"], "generic")

        # 2) i18n helpers
        self.assertEqual(normalize_language("Tiếng Việt"), "vi")
        self.assertEqual(normalize_language("vi"), "vi")
        self.assertEqual(normalize_language("English"), "en")
        self.assertEqual(preset_key_to_label("eco", "vi"), "Siêu nhẹ CPU")
        self.assertEqual(preset_label_to_key("Siêu nhẹ CPU"), "eco")
        self.assertEqual(tr("en", "nav_overview"), "Overview")
        self.assertEqual(tr("vi", "nav_overview"), "Tổng quan")

        # 3) Generic detector outputs clean Playing / Đang chơi with no device/battery by default
        lq_meta = GameMetadata(
            package="com.garena.game.kgvn",
            name="Garena Liên Quân Mobile",
            is_game=True,
            detector="generic",
        )
        self.assertEqual(create_detector(lq_meta, language="en").analyze(None, lq_meta).state, "Playing")
        self.assertEqual(create_detector(lq_meta, language="vi").analyze(None, lq_meta).state, "Đang chơi")

        # 4) PUBG Mobile detector outputs clean Vietnamese when language="vi"
        fake_vision = MagicMock()
        fake_vision.match_template.return_value = 0.0
        pubg_meta = GameMetadata(package="com.vng.pubgmobile", name="PUBG Mobile VN", is_game=True, detector="pubg_mobile")
        frame = np.zeros((576, 1280, 3), dtype=np.uint8)
        det_vi = PubgMobileDetector(vision=fake_vision, profile_name="pubg_mobile", language="vi")
        fake_vision.read_text.return_value = "BẮT ĐẦU"
        fake_vision.read_lines.return_value = [
            ("Tắt Lấp Đầy Đội | TPP 4", 0.90),
            ("Cổ Điển - Xếp Hạng | Erangel", 0.92),
        ]
        out_lobby_vi = det_vi.analyze(frame, pubg_meta)
        self.assertEqual(out_lobby_vi.state, "Ở sảnh • Cổ Điển - Erangel - Xếp Hạng • Squad • TPP")

        fake_vision.read_text.side_effect = ["", "", "", "", "Số Người Chơi 88"]
        fake_vision.read_boxes.side_effect = [
            [("Sö ThiBäng Gid-Erangel- Xép Hang", 0.87, (0.2, 0.5, 0.98, 0.95))],
            [("Kirito", 0.85, (0.1, 0.48, 0.45, 0.54)), ("DongDoi", 0.85, (0.1, 0.59, 0.45, 0.65))],
        ]
        out_match_vi = det_vi.analyze(frame, pubg_meta)
        self.assertEqual(
            out_match_vi.state,
            "Trong trận • Cổ Điển - Erangel (Sử Thi Băng Giá) - Xếp Hạng • Squad 2/4 • TPP",
        )
        self.assertEqual(out_match_vi.large_text, "Erangel - Sử Thi Băng Giá")

        # 5) Config defaults & v1 -> v2 migration hide device name & battery by default
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            v1_cfg_file = tmp_path / "v1_config.json"
            v1_cfg_file.write_text(
                json.dumps({"display": {"show_device_info": True, "show_battery": True}}),
                encoding="utf-8",
            )
            migrated = load_config(v1_cfg_file)
            self.assertEqual(migrated.language, "en")
            self.assertFalse(migrated.display.show_device_info)
            self.assertFalse(migrated.display.show_battery)

            # Session tick with migrated config omits device model & battery from Discord status
            adb = MagicMock()
            adb.get_installed_game_packages.return_value = {"com.garena.game.kgvn"}
            adb.get_device_snapshot.return_value = DeviceSnapshot(
                "dev1", True, "com.garena.game.kgvn", "Main", 42, "V2426A"
            )
            presence = MagicMock()
            games_file = tmp_path / "games.json"
            games_file.write_text(
                json.dumps({"com.garena.game.kgvn": {"name": "Garena Liên Quân Mobile", "detector": "generic"}}),
                encoding="utf-8",
            )
            resolver = MetadataResolver(GameRegistry(games_file), auto_detect_games=False, cache_dir=tmp_path)
            ctrl = RpcSessionController(migrated, adb, resolver, presence, vision=None, logger=lambda _: None)
            ctrl.tick(now=10.0)
            kwargs = presence.update.call_args.kwargs
            self.assertEqual(kwargs["details"], "Garena Liên Quân Mobile")
            self.assertEqual(kwargs["state"], "Playing")
            self.assertEqual(kwargs["small_text"], "")

            # Saving explicit v2 preferences (including language="vi") persists properly
            migrated.language = "vi"
            migrated.display.show_device_info = True
            save_config(migrated, v1_cfg_file)
            raw_saved = json.loads(v1_cfg_file.read_text(encoding="utf-8"))
            self.assertEqual(raw_saved["config_version"], CONFIG_SCHEMA_VERSION)
            reloaded = load_config(v1_cfg_file)
            self.assertEqual(reloaded.language, "vi")
            self.assertTrue(reloaded.display.show_device_info)
            self.assertFalse(reloaded.display.show_battery)

    def test_presence_manager_promotes_game_name_to_bold_title(self) -> None:
        from core.presence import PresenceManager, StatusDisplayType

        pm = PresenceManager(client_id="123456", status_display_type="details")
        fake_rpc = MagicMock()
        pm._rpc = fake_rpc
        pm._connected = True

        # Multi-segment PUBG state splits cleanly under bold game name
        pm.update(
            details="PUBG Mobile VN",
            state="In Lobby • Classic - Rondo - Ranked • Squad • TPP",
            large_image="https://example.com/pubg.png",
        )
        sent_pubg = fake_rpc.update.call_args.kwargs
        self.assertEqual(sent_pubg["name"], "PUBG Mobile VN")
        self.assertEqual(sent_pubg["details"], "In Lobby")
        self.assertEqual(sent_pubg["state"], "Classic - Rondo - Ranked • Squad • TPP")
        if StatusDisplayType is not None:
            self.assertEqual(sent_pubg["status_display_type"], StatusDisplayType.NAME)

        # Generic single-phrase state avoids duplicate title and omits empty 3rd line
        pm.update(
            details="Garena Liên Quân Mobile",
            state="Playing",
            large_image="https://example.com/lq.png",
        )
        sent_lq = fake_rpc.update.call_args.kwargs
        self.assertEqual(sent_lq["name"], "Garena Liên Quân Mobile")
        self.assertEqual(sent_lq["details"], "Playing")
        self.assertNotIn("state", sent_lq)

    def test_phoenix_rust_ipc_discovery_skips_broken_exists_probe(self) -> None:
        from core.presence import _iter_discord_ipc_candidates

        fake_entry_1 = MagicMock()
        fake_entry_1.name = "discord-ipc-2"
        fake_entry_0 = MagicMock()
        fake_entry_0.name = "discord-ipc-0"
        with patch("core.presence.sys.platform", "win32"), patch(
            "core.presence.os.scandir", return_value=[fake_entry_1, fake_entry_0]
        ), patch("core.presence.os.path.exists", return_value=False):
            pipes = _iter_discord_ipc_candidates()
            self.assertEqual(pipes, [r"\\.\pipe\discord-ipc-0", r"\\.\pipe\discord-ipc-2"])


if __name__ == "__main__":
    unittest.main()
