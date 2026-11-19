"""Deep state detector for PUBG Mobile variants (VN / Global / Flash / Beta)."""

from __future__ import annotations

import re
from typing import Optional

import cv2
import numpy as np
from rapidfuzz import fuzz

from core.i18n import (
    translate_playing_state,
    translate_pubg_event,
    translate_pubg_event_fallback,
    translate_pubg_map,
    translate_pubg_play_mode,
    translate_pubg_ranked,
    translate_pubg_scene,
    translate_pubg_team_fallback,
)
from core.metadata_resolver import GameMetadata
from core.vision import (
    contains_any_keyword,
    crop_roi,
    fuzzy_match_dict,
    is_landscape,
    strip_accents,
)
from detectors.base import BaseGameDetector, PresenceOutput


_SQUAD_COUNT_RE = re.compile(r"\b([1-4])\s*/\s*([1-4])\b")
_MATCHMAKING_TIMER_RE = re.compile(r"(?:^|\s)(0\d\s*:\s*\d{2})\b")
_LOADING_PCT_RE = re.compile(r"\b\d{1,3}\s*%")
_VERSION_OR_DATE_RE = re.compile(r"\b(?:20\d{2}[-/]\d{1,2}|\d+\.\d+\.\d+)\b")
_TRAINING_TIMER_RE = re.compile(r"\b\d+\s*[gh]\s*\d+\s*[pm]\b", re.IGNORECASE)
_RESULT_RANK_RE = re.compile(r"#\s*(\d{1,3})\b")
# Matches e.g. "TPP 4", "TPP4", "TPP | 44", "TPP | 2 4" (taking the last team digit 1/2/4)
_TEAM_DIGIT_RE = re.compile(
    r"\b(?:T\s*P\s*P|F\s*P\s*P|TPP|FPP|TP|FP)(?=\b|[0-9|/:])[^0-9A-Za-z]{0,12}(?:[0-9]{1,2}\s+)?[0-9]{0,2}([124])(?=\b|[^0-9])"
)
_AUTO_MATCH_NOISE_RE = re.compile(
    r"(?:tắt|bật|tat|bat)?\s*(?:lấp|lap|láp|lập)?\s*(?:đầy|day|đấy|đây|dy|bay)?\s*(?:đội|doi|đôi|dôi|b[oô]i|bor|dor)|auto[-\s]*matching",
    re.IGNORECASE,
)
_DISTANCE_MARKER_RE = re.compile(r"^\d+\s*(?:m|km|ms|s|%|fps)\b", re.IGNORECASE)
_SIZE_TO_MODE = {1: "Solo", 2: "Duo", 4: "Squad"}
_TEAMMATE_CONTROL_NOISE = (
    "tự động",
    "tu dong",
    "tu bong",
    "tu oong",
    "ty dong",
    "nhảy",
    "nhay",
    "chạy",
    "liên tục",
    "bung dù",
    "độ cao",
    "tốc độ",
    "lần triệu hồi",
    "lan trieu",
    "km/giờ",
    "tất cả",
    "mét",
    "chiến đấu",
    "hộp đồ",
    "đã nhặt",
    "theo sau",
    "nhấn giữ",
)
_LOBBY_WATERMARK_NOISE = ("kho đồ", "xưởng", "huyết sắc", "mùa giải")
_RANKED_NOISE = (
    "không xếp hạng",
    "khong xep hang",
    "khong xep",
    "không xếp",
    "unranked",
    "xếp hạng",
    "xep hang",
    "xp hang",
    "ranked",
)


_UNRANKED_WORD_RE = re.compile(r"\bunranked\b", re.IGNORECASE)
_RANKED_WORD_RE = re.compile(r"\branked\b", re.IGNORECASE)


def _detect_ranked_label(text: str) -> str:
    """Detect Ranked vs Unranked accurately without letting 'unranked' fuzzy-match '- ranked'."""
    if _UNRANKED_WORD_RE.search(text) or contains_any_keyword(text, ["khong xep", "không xếp"], score_cutoff=80.0):
        return "Unranked"
    if _RANKED_WORD_RE.search(text) or contains_any_keyword(text, ["xếp hạng", "xep hang", "xp hang"], score_cutoff=78.0):
        return "Ranked"
    return ""


class PubgMobileDetector(BaseGameDetector):
    """Detects Lobby vs Loading vs In-Match, Game Mode, Map, Themed Event, Perspective, and Squad size."""

    def __init__(
        self,
        vision=None,
        profile_name: str = "pubg_mobile",
        language: str = "en",
    ) -> None:
        super().__init__(vision=vision, profile_name=profile_name, language=language)
        self.scene: str = "UNKNOWN"
        self.play_mode: str = ""
        self.map_name: str = ""
        self.is_themed_event: bool = False
        self.event_name: str = ""
        self.ranked_label: str = ""
        self.team_mode: str = ""
        self.max_team_size: int = 4
        self.team_count: Optional[int] = None
        self.perspective: str = ""
        self.result_placement: str = ""
        self.match_locked: bool = False

        # Stabilizers
        self._pending_team_mode: str = ""
        self._allow_instant_team_switch: bool = True
        self._from_mode_select: bool = False
        self._team_count_samples: list[int] = []
        self._pending_team_count: Optional[int] = None
        self._pending_team_count_streak: int = 0
        self._team_count_locked: bool = False
        self._non_event_wm_streak: int = 0
        self._pending_dynamic_event: str = ""
        self._watermark_settled: bool = False
        self._in_match_tick: int = 0
        self._is_training_grounds: bool = False
        self._return_lobby_miss_streak: int = 0

    @property
    def is_settled_in_match(self) -> bool:
        """True once match map, watermark and squad count are locked (enables low-CPU throttling)."""
        return (
            self.scene == "IN_MATCH"
            and bool(self.map_name)
            and self._watermark_settled
            and (self.team_mode == "Solo" or self._team_count_locked)
        )

    def reset(self) -> None:
        self.scene = "UNKNOWN"
        self.play_mode = ""
        self.map_name = ""
        self.is_themed_event = False
        self.event_name = ""
        self.ranked_label = ""
        self.team_mode = ""
        self.max_team_size = 4
        self.perspective = ""
        self.result_placement = ""
        self.match_locked = False
        self._pending_team_mode = ""
        self._allow_instant_team_switch = True
        self._from_mode_select = False
        self._non_event_wm_streak = 0
        self._pending_dynamic_event = ""
        self._watermark_settled = False
        self._in_match_tick = 0
        self._is_training_grounds = False
        self._return_lobby_miss_streak = 0
        self._reset_match_teammate_state()

    def _reset_match_teammate_state(self) -> None:
        self.team_count = None
        self._team_count_samples = []
        self._pending_team_count = None
        self._pending_team_count_streak = 0
        self._team_count_locked = False

    def analyze(
        self,
        frame: Optional[np.ndarray],
        meta: GameMetadata,
        device_tag: str = "",
    ) -> PresenceOutput:
        prev_scene = self.scene

        if self.vision is not None and is_landscape(frame):
            assert frame is not None
            self._update_state_from_frame(frame)

        reset_timer = prev_scene != "IN_MATCH" and self.scene == "IN_MATCH"
        state_text = self._format_state(device_tag)
        party_id = ""
        party_size: Optional[list[int]] = None
        if self.scene in ("LOBBY", "MATCHMAKING", "IN_MATCH") and self.team_count is not None and self.max_team_size > 1:
            party_id = f"{meta.package}-{self.team_mode or 'team'}"
            party_size = [self.team_count, self.max_team_size]

        display_map = translate_pubg_map(self.map_name, self.language) if self.map_name else ""
        display_play = translate_pubg_play_mode(self.play_mode, self.language) if self.play_mode else ""
        display_event = translate_pubg_event(self.event_name, self.language) if self.event_name else ""
        large_text = display_map or display_play or meta.name
        if display_map and display_event and display_event.lower() not in display_map.lower():
            large_text = f"{display_map} - {display_event}"

        return PresenceOutput(
            details=meta.name,
            state=state_text,
            large_image=meta.icon_url,
            large_text=large_text,
            small_text=device_tag,
            large_url=meta.store_url,
            party_id=party_id,
            party_size=party_size,
            reset_timer=reset_timer,
        )

    def _enter_match_frame(
        self,
        frame: np.ndarray,
        prefetched_wm: Optional[list[tuple[str, float]]],
        is_training: bool = False,
    ) -> None:
        if self.scene != "IN_MATCH":
            self._reset_match_teammate_state()
            self._non_event_wm_streak = 0
            self._pending_dynamic_event = ""
            self._watermark_settled = False
            self._in_match_tick = 0
            self.result_placement = ""
            self._is_training_grounds = is_training
        self.scene = "IN_MATCH"
        self.match_locked = True
        self._from_mode_select = False
        self._in_match_tick += 1

        if is_training or self._is_training_grounds:
            self._is_training_grounds = True
            self.play_mode = "Training"
            self.map_name = "Training Grounds"
            self.ranked_label = ""
            self.event_name = ""
            self.is_themed_event = False
            self.team_mode = ""
            self.team_count = None
            self.perspective = ""
            self._watermark_settled = True
            self._team_count_locked = True
            return

        # Once watermark / squad count are settled, re-verify only periodically to save ~85% OCR CPU
        if prefetched_wm is not None or not self._watermark_settled or (self._in_match_tick % 5 == 0):
            self._read_match_watermark(frame, prefetched_lines=prefetched_wm)
        if not self._team_count_locked or (self._in_match_tick % 5 == 0):
            self._read_match_teammates(frame)

    def _enter_lobby_scene(self, kind: str, frame: np.ndarray) -> None:
        if self.scene not in ("LOBBY", "MATCHMAKING"):
            self._reset_match_teammate_state()
            self._non_event_wm_streak = 0
            self._pending_dynamic_event = ""
            self._watermark_settled = False
            self._in_match_tick = 0
            self._is_training_grounds = False
            self.result_placement = ""
            if self._from_mode_select:
                # User visited Mode Select and may have switched team mode or toggled themed mode
                self._allow_instant_team_switch = True
                self.is_themed_event = False
                self.event_name = ""
        self.scene = kind
        self.match_locked = False
        self._read_lobby_details(frame)
        self._from_mode_select = False

    def _enter_mode_select(self) -> None:
        if self.scene in ("IN_MATCH", "MATCH_RESULTS"):
            self._reset_match_teammate_state()
            self._watermark_settled = False
            self._in_match_tick = 0
            self._is_training_grounds = False
            self.result_placement = ""
        self.scene = "MODE_SELECT"
        self.match_locked = False
        self._from_mode_select = True

    def _enter_results_scene(self) -> None:
        if self.scene != "MATCH_RESULTS":
            self._reset_match_teammate_state()
            self._watermark_settled = False
            self._in_match_tick = 0
            self._is_training_grounds = False
        self.scene = "MATCH_RESULTS"
        self.match_locked = False

    def _enter_loading_scene(self, kind: str) -> None:
        if self.scene == "IN_MATCH":
            self._reset_match_teammate_state()
            self._watermark_settled = False
            self._in_match_tick = 0
            self._is_training_grounds = False
        if kind == "LOADING_MATCH" and self._from_mode_select:
            # Entered Training Grounds / WOW directly from Mode Select without returning to Lobby
            self.play_mode = ""
            self.map_name = ""
            self.event_name = ""
            self.is_themed_event = False
            self.ranked_label = ""
            self.team_mode = ""
            self.perspective = ""
            self._from_mode_select = False
        if kind in ("RETURNING_LOBBY", "LAUNCHING"):
            self.result_placement = ""
            if self.play_mode == "Training" or self.map_name == "Training Grounds":
                self.play_mode = ""
                self.map_name = ""
            self._reset_match_teammate_state()
        self._return_lobby_miss_streak = 0
        self.scene = kind

    def _update_state_from_frame(self, frame: np.ndarray) -> None:
        assert self.vision is not None

        # Path 1: Already IN_MATCH -> fast 1-crop HUD check first; if match ended, check Results / Return Loading
        if self.scene == "IN_MATCH":
            is_match, prefetched_wm, is_training = self._detect_match(frame)
            if is_match:
                self._enter_match_frame(frame, prefetched_wm, is_training=is_training)
                return
            if self._detect_match_results(frame):
                self._enter_results_scene()
                return
            load_kind = self._detect_loading_kind(frame)
            if load_kind:
                self._enter_loading_scene(load_kind)
                return
            lobby_kind = self._detect_lobby_kind(frame)
            if lobby_kind:
                self._enter_lobby_scene(lobby_kind, frame)
                return
            if self._detect_mode_select(frame):
                self._enter_mode_select()
                return
            return

        # Path 2: Already MATCH_RESULTS -> stay while browsing medals/MVP/podium, then catch Return to Lobby
        if self.scene == "MATCH_RESULTS":
            if self._detect_match_results(frame):
                self._enter_results_scene()
                return
            load_kind = self._detect_loading_kind(frame)
            if load_kind:
                self._enter_loading_scene(load_kind)
                return
            lobby_kind = self._detect_lobby_kind(frame)
            if lobby_kind:
                self._enter_lobby_scene(lobby_kind, frame)
                return
            if self._detect_mode_select(frame):
                self._enter_mode_select()
                return
            is_match, prefetched_wm, is_training = self._detect_match(frame)
            if is_match:
                self._enter_match_frame(frame, prefetched_wm, is_training=is_training)
                return
            return

        # Path 3: Already on a Loading screen -> 1-crop fast check while progress bar ticks
        if self.scene in ("LOADING_MATCH", "RETURNING_LOBBY"):
            load_kind = self._detect_loading_kind(frame)
            if load_kind:
                self._enter_loading_scene(load_kind)
                return

        # Path 4: General Detection (UNKNOWN, LAUNCHING, LOBBY, MATCHMAKING, MODE_SELECT, or loading finished)
        lobby_kind = self._detect_lobby_kind(frame)
        if lobby_kind:
            self._enter_lobby_scene(lobby_kind, frame)
            return

        if self._detect_mode_select(frame):
            self._enter_mode_select()
            return

        is_match, prefetched_wm, is_training = self._detect_match(frame)
        if is_match:
            self._enter_match_frame(frame, prefetched_wm, is_training=is_training)
            return

        if self._detect_match_results(frame):
            self._enter_results_scene()
            return

        load_kind = self._detect_loading_kind(frame)
        if load_kind:
            self._enter_loading_scene(load_kind)
            return

        if self.scene in ("UNKNOWN", "LAUNCHING") and self._detect_launching(frame):
            self.scene = "LAUNCHING"
            return

        # If return-to-lobby loading bar disappeared for 2 consecutive frames (e.g. user jumped straight
        # into Season / Shop / Inventory submenu), promote cleanly to LOBBY so it never sticks loading.
        if self.scene == "RETURNING_LOBBY":
            self._return_lobby_miss_streak += 1
            if self._return_lobby_miss_streak >= 2:
                self._return_lobby_miss_streak = 0
                self.scene = "LOBBY"

    def _detect_lobby_kind(self, frame: np.ndarray) -> str:
        """Detect Lobby ('LOBBY') vs active Matchmaking ('MATCHMAKING') from bottom-left start button."""
        assert self.vision is not None
        roi = self.get_roi("lobby_start_btn")
        if not roi:
            return ""
        crop = crop_roi(frame, roi)

        text = self.vision.read_text(crop, preprocess_mode="bright_text")
        low = text.lower()
        if (
            _LOADING_PCT_RE.search(text)
            or "utc" in low
            or "hdr" in low
            or _VERSION_OR_DATE_RE.search(text)
        ):
            return ""

        mm_kws = self.profile.get("matchmaking_keywords", [])
        if _MATCHMAKING_TIMER_RE.search(text) or (mm_kws and contains_any_keyword(text, mm_kws)):
            return "MATCHMAKING"

        tmpl = self.get_template_path("lobby_start")
        if tmpl and self.vision.match_template(crop, tmpl) > 0:
            return "LOBBY"

        start_kws = self.profile.get("lobby_start_keywords") or self.profile.get("lobby_keywords", [])
        if contains_any_keyword(text, start_kws):
            return "LOBBY"
        return ""

    def _detect_lobby(self, frame: np.ndarray) -> bool:
        return bool(self._detect_lobby_kind(frame))

    def _detect_launching(self, frame: np.ndarray) -> bool:
        """Detect game boot splash, checking-for-updates bar, or center PUBG MOBILE title screen."""
        assert self.vision is not None
        launch_kws = self.profile.get("launch_keywords", [])

        splash_roi = self.get_roi("launch_splash")
        if splash_roi:
            crop = crop_roi(frame, splash_roi)
            text = self.vision.read_text(crop, preprocess_mode="default")
            if not text:
                text = self.vision.read_text(crop, preprocess_mode="bright_text")
            if text:
                low = text.lower()
                if (launch_kws and contains_any_keyword(text, launch_kws, score_cutoff=80.0)) or (
                    "pubg" in low and "mobile" in low
                ):
                    return True

        status_roi = self.get_roi("launch_status_bottom")
        if status_roi and launch_kws:
            text = self.vision.read_text(crop_roi(frame, status_roi), preprocess_mode="default")
            if text and contains_any_keyword(text, launch_kws, score_cutoff=78.0):
                return True
        return False

    def _detect_mode_select(self, frame: np.ndarray) -> bool:
        assert self.vision is not None
        roi = self.get_roi("mode_select_sidebar")
        if roi:
            text = self.vision.read_text(crop_roi(frame, roi), preprocess_mode="default")
            if not text:
                text = self.vision.read_text(crop_roi(frame, roi), preprocess_mode="bright_text")
            if contains_any_keyword(text, self.profile.get("mode_select_keywords", [])):
                return True

        if self.scene in ("LOBBY", "MATCHMAKING", "MODE_SELECT"):
            ms_roi = self.get_roi("match_settings_header")
            ms_kws = self.profile.get("match_settings_keywords", [])
            if ms_roi and ms_kws:
                ms_text = self.vision.read_text(crop_roi(frame, ms_roi), preprocess_mode="default")
                if ms_text and contains_any_keyword(ms_text, ms_kws, score_cutoff=80.0):
                    return True
        return False

    def _ocr_watermark_lines(self, frame: np.ndarray) -> list[tuple[str, float]]:
        """Read bottom-right in-match watermark lines cleanly (supports both real VisionEngine and legacy mocks)."""
        assert self.vision is not None
        roi = self.get_roi("match_map_watermark")
        if not roi:
            return []
        crop = crop_roi(frame, roi)
        if crop.size == 0:
            return []

        if hasattr(self.vision, "read_boxes"):
            boxed = self.vision.read_boxes(crop, min_score=0.45, preprocess_mode="bright_text")
            if isinstance(boxed, list):
                lines = [(txt, sc) for txt, sc, _ in boxed if len(re.sub(r"[^0-9A-Za-zÀ-ỹ]+", "", txt)) >= 3]
                if not lines or not any(
                    fuzzy_match_dict(txt, self.profile.get("maps", {}), score_cutoff=84.0) for txt, _ in lines
                ):
                    boxed_def = self.vision.read_boxes(crop, min_score=0.45, preprocess_mode="default")
                    if isinstance(boxed_def, list):
                        def_lines = [
                            (txt, sc)
                            for txt, sc, _ in boxed_def
                            if len(re.sub(r"[^0-9A-Za-zÀ-ỹ]+", "", txt)) >= 3
                        ]
                        if def_lines:
                            # Prefer whichever pass recognized a map, else merge
                            if any(
                                fuzzy_match_dict(txt, self.profile.get("maps", {}), score_cutoff=84.0)
                                for txt, _ in def_lines
                            ):
                                return def_lines
                            lines = lines or def_lines
                return lines

        # Legacy mock fallback (tests mocking read_text)
        wm_text = self.vision.read_text(crop, preprocess_mode="bright_text")
        if not wm_text:
            wm_text = self.vision.read_text(crop, preprocess_mode="default")
        return [(wm_text, 0.9)] if wm_text else []

    def _detect_match(self, frame: np.ndarray) -> tuple[bool, Optional[list[tuple[str, float]]], bool]:
        assert self.vision is not None
        for roi_key in ("match_alive", "match_alive_alt"):
            roi = self.get_roi(roi_key)
            if not roi:
                continue
            crop = crop_roi(frame, roi)
            if roi_key == "match_alive":
                tmpl = self.get_template_path("match_alive_icon")
                if tmpl and self.vision.match_template(crop, tmpl) > 0:
                    return True, None, False

            text = self.vision.read_text(crop, preprocess_mode="default")
            if not text:
                text = self.vision.read_text(crop, preprocess_mode="bright_text")
            if roi_key == "match_alive" and _TRAINING_TIMER_RE.search(text):
                return True, None, True
            if contains_any_keyword(text, self.profile.get("match_keywords", [])):
                return True, None, False

        wm_lines = self._ocr_watermark_lines(frame)
        if wm_lines:
            joined = " ".join(txt for txt, _ in wm_lines)
            if (
                not contains_any_keyword(joined, _LOBBY_WATERMARK_NOISE, score_cutoff=80.0)
                and fuzzy_match_dict(joined, self.profile.get("maps", {}), score_cutoff=84.0)
            ):
                return True, wm_lines, False

        # Spawn Island countdown ("Trận chiến bắt đầu sau 20 giây") & Team Assemble ("Tập Hợp Đội!")
        if self.scene in ("LOADING_MATCH", "IN_MATCH"):
            cd_kws = self.profile.get("match_countdown_keywords", [])
            if cd_kws:
                for roi_key in ("match_countdown", "match_assemble"):
                    roi = self.get_roi(roi_key)
                    if not roi:
                        continue
                    text = self.vision.read_text(crop_roi(frame, roi), preprocess_mode="default")
                    if text and contains_any_keyword(text, cd_kws, score_cutoff=78.0):
                        return True, None, False

        return False, None, False

    def _detect_match_results(self, frame: np.ndarray) -> bool:
        """Detect post-match summary screens (Victory / Defeat / Rating / MVP Podium)."""
        assert self.vision is not None
        btn_hit = False
        btn_kws = self.profile.get("result_button_keywords", [])
        btn_roi = self.get_roi("result_action_btn")
        if btn_roi and btn_kws:
            crop = crop_roi(frame, btn_roi)
            btn_text = self.vision.read_text(crop, preprocess_mode="default")
            if not btn_text:
                btn_text = self.vision.read_text(crop, preprocess_mode="bright_text")
            if btn_text and contains_any_keyword(btn_text, btn_kws, score_cutoff=82.0):
                btn_hit = True

        header_hit = False
        header_text = ""
        header_roi = self.get_roi("result_header")
        header_kws = self.profile.get("result_header_keywords", [])
        if header_roi and (btn_hit or self.scene in ("IN_MATCH", "MATCH_RESULTS")):
            header_text = self.vision.read_text(crop_roi(frame, header_roi), preprocess_mode="default")
            if header_text and header_kws and contains_any_keyword(header_text, header_kws, score_cutoff=80.0):
                header_hit = True

        if not (btn_hit or header_hit):
            return False

        if header_text:
            rank_match = _RESULT_RANK_RE.search(header_text)
            if rank_match:
                rank_num = int(rank_match.group(1))
                if 1 <= rank_num <= 100:
                    self.result_placement = f"#{rank_num}"

        # Populate mode/map/team from top-right summary header if not already known from the match
        if not self.map_name:
            info_roi = self.get_roi("result_mode_info")
            if info_roi:
                info_text = self.vision.read_text(crop_roi(frame, info_roi), preprocess_mode="default")
                if not info_text:
                    info_text = self.vision.read_text(crop_roi(frame, info_roi), preprocess_mode="bright_text")
                if info_text:
                    self._parse_mode_text(info_text, preserve_existing=False)
        return True

    def _read_match_watermark(
        self,
        frame: np.ndarray,
        prefetched_lines: Optional[list[tuple[str, float]]] = None,
    ) -> None:
        lines = prefetched_lines if prefetched_lines is not None else self._ocr_watermark_lines(frame)
        if not lines:
            return
        joined = " ".join(txt for txt, _ in lines)
        if contains_any_keyword(joined, _LOBBY_WATERMARK_NOISE, score_cutoff=80.0):
            return
        self._parse_watermark_lines(lines)

    def _parse_watermark_lines(self, lines: list[tuple[str, float]]) -> None:
        """Parse in-match bottom-right watermark (`<Event> - <Map> - <Ranked>` or `<Map> - <Ranked>`)."""
        maps = self.profile.get("maps", {})
        joined = " ".join(txt for txt, _ in lines)

        # Prefer the single line containing the map (avoids adjacent HUD button noise like 'IZ'/'IL')
        best_line = joined
        best_score = max((sc for _, sc in lines), default=0.8)
        matched_map: Optional[str] = None
        for txt, sc in lines:
            m = fuzzy_match_dict(txt, maps, score_cutoff=84.0)
            if m:
                matched_map = m
                best_line = txt
                best_score = sc
                break
        if matched_map is None:
            matched_map = fuzzy_match_dict(joined, maps, score_cutoff=84.0)

        if matched_map:
            self.map_name = matched_map

        # Lock ranked label once established in-match so OCR noise ("Khiang Xp Hang") never flips Unranked -> Ranked
        if not self.ranked_label:
            detected_ranked = _detect_ranked_label(joined)
            if detected_ranked:
                self.ranked_label = detected_ranked

        # 1) Match known themed events on full watermark line
        matched_event = self._match_themed_event(best_line, score_cutoff=80.0)
        if not matched_event and best_line != joined:
            matched_event = self._match_themed_event(joined, score_cutoff=80.0)
        if matched_event:
            self.event_name = matched_event
            self.is_themed_event = True
            self._non_event_wm_streak = 0
            self._pending_dynamic_event = ""
            self._watermark_settled = bool(self.map_name)
            return

        # 2) Inspect dash-separated structure: `<Event> - <Map> - <Ranked>` vs `<Map> - <Ranked>`
        if matched_map:
            segments = [seg.strip(" <>•:|/()") for seg in re.split(r"[-–—|]", best_line) if seg.strip(" <>•:|/()")]
            map_idx = -1
            for idx, seg in enumerate(segments):
                if fuzzy_match_dict(seg, {matched_map: maps.get(matched_map, [])}, score_cutoff=80.0):
                    map_idx = idx
                    break

            if map_idx > 0:
                prefix = " - ".join(segments[:map_idx]).strip()
                prefix_event = self._match_themed_event(prefix, score_cutoff=76.0)
                if prefix_event:
                    self.event_name = prefix_event
                    self.is_themed_event = True
                    self._non_event_wm_streak = 0
                    self._pending_dynamic_event = ""
                    self._watermark_settled = True
                    return

                event_kws = self.profile.get("event_keywords", [])
                if event_kws and contains_any_keyword(prefix, event_kws, score_cutoff=78.0):
                    self.is_themed_event = True
                    self._non_event_wm_streak = 0
                    self._watermark_settled = True
                    return

                if self._is_valid_dynamic_event_name(prefix):
                    self._non_event_wm_streak = 0
                    if self._pending_dynamic_event == prefix or (best_score >= 0.85 and not self.event_name):
                        self.event_name = prefix[:32]
                        self.is_themed_event = True
                        self._pending_dynamic_event = ""
                        self._watermark_settled = True
                    else:
                        self._pending_dynamic_event = prefix
                    return

            elif map_idx == 0:
                event_kws = self.profile.get("event_keywords", [])
                if event_kws and contains_any_keyword(best_line, event_kws, score_cutoff=80.0):
                    self.is_themed_event = True
                    self._non_event_wm_streak = 0
                    self._watermark_settled = True
                else:
                    # Clean non-event watermark (`Livik - Xếp Hạng` / `Nusa - Không Xếp Hạng`)
                    self._non_event_wm_streak += 1
                    self._pending_dynamic_event = ""
                    if self._non_event_wm_streak >= 2:
                        self.event_name = ""
                        self.is_themed_event = False
                        self._watermark_settled = True
                return

        # 3) Generic event keyword fallback
        event_kws = self.profile.get("event_keywords", [])
        if event_kws and contains_any_keyword(best_line, event_kws, score_cutoff=80.0):
            self.is_themed_event = True
            self._non_event_wm_streak = 0

    def _match_themed_event(self, text: str, score_cutoff: float = 80.0) -> Optional[str]:
        themed_events = self.profile.get("themed_events", {})
        if not themed_events or not text:
            return None
        hit = fuzzy_match_dict(text, themed_events, score_cutoff=score_cutoff)
        if hit:
            return hit

        # Space-collapsed fuzzy check handles merged OCR like "Sö ThiBäng Gid" -> "Sử Thi Băng Giá"
        collapsed_text = re.sub(r"[^a-z0-9]+", "", strip_accents(text))
        if len(collapsed_text) < 6:
            return None
        best_label: Optional[str] = None
        best_score = 0.0
        min_collapsed_cutoff = max(score_cutoff, 82.0)
        for canonical, aliases in themed_events.items():
            for alias in (canonical, *aliases):
                collapsed_alias = re.sub(r"[^a-z0-9]+", "", strip_accents(alias))
                if len(collapsed_alias) < 7 or len(collapsed_text) < int(len(collapsed_alias) * 0.7):
                    continue
                score = float(fuzz.partial_ratio(collapsed_alias, collapsed_text))
                if score >= min_collapsed_cutoff and score > best_score:
                    best_score = score
                    best_label = canonical
        return best_label

    def _is_valid_dynamic_event_name(self, prefix: str) -> bool:
        cleaned = prefix.strip(" <>•:|/()-")
        if len(cleaned) < 4:
            return False
        letters = sum(1 for ch in cleaned if ch.isalpha())
        if letters < 4 or (letters / max(1, len(cleaned.replace(" ", "")))) < 0.6:
            return False
        if contains_any_keyword(cleaned, _RANKED_NOISE, score_cutoff=80.0):
            return False
        if contains_any_keyword(cleaned, _LOBBY_WATERMARK_NOISE, score_cutoff=80.0):
            return False
        if fuzzy_match_dict(cleaned, self.profile.get("play_modes", {}), score_cutoff=82.0):
            return False
        if fuzzy_match_dict(cleaned, self.profile.get("maps", {}), score_cutoff=82.0):
            return False
        return True

    def _detect_loading_kind(self, frame: np.ndarray) -> str:
        """Distinguish LAUNCHING (boot load), LOADING_MATCH (Ban Pan / entering match), and RETURNING_LOBBY."""
        assert self.vision is not None
        roi = self.get_roi("loading_header")
        if not roi:
            return ""
        crop = crop_roi(frame, roi)

        tmpl = self.get_template_path("loading_badge")
        tmpl_hit = bool(tmpl and self.vision.match_template(crop, tmpl) > 0)

        # 'default' reads both the left % progress and right-side Ban Pan 3.0 cleanly
        text = self.vision.read_text(crop, preprocess_mode="default")
        # Real loading bars are short (~20-90 chars); reject long rules/notice paragraphs (>130 chars)
        if len(text) > 130:
            return ""
        ban_pan_kws = self.profile.get("ban_pan_keywords", [])
        has_ban_pan = bool(text and ban_pan_kws and contains_any_keyword(text, ban_pan_kws, score_cutoff=86.0))
        has_pct = bool(text and _LOADING_PCT_RE.search(text))

        if not (has_ban_pan or has_pct):
            bright_text = self.vision.read_text(crop, preprocess_mode="bright_text")
            if bright_text and len(bright_text) <= 130:
                text = f"{text} {bright_text}".strip()
                has_ban_pan = bool(ban_pan_kws and contains_any_keyword(text, ban_pan_kws, score_cutoff=86.0))
                has_pct = bool(_LOADING_PCT_RE.search(text))

        if len(text) > 130:
            return ""

        has_generic_loading = bool(
            text and contains_any_keyword(text, self.profile.get("loading_keywords", []), score_cutoff=88.0)
        )
        if not (has_ban_pan or has_pct or has_generic_loading or tmpl_hit):
            return ""

        if text and not self.map_name:
            matched_map = fuzzy_match_dict(text, self.profile.get("maps", {}), score_cutoff=84.0)
            if matched_map:
                self.map_name = matched_map

        # Ban Pan 3.0 ONLY scans when loading INTO a match or training grounds
        if has_ban_pan:
            return "LOADING_MATCH"
        if self.scene in ("UNKNOWN", "LAUNCHING"):
            return "LAUNCHING"
        if self.scene in ("IN_MATCH", "MATCH_RESULTS", "RETURNING_LOBBY"):
            return "RETURNING_LOBBY"
        return "LOADING_MATCH"

    def _detect_loading(self, frame: np.ndarray) -> bool:
        return bool(self._detect_loading_kind(frame))

    def _read_lobby_details(self, frame: np.ndarray) -> None:
        assert self.vision is not None
        mode_roi = self.get_roi("lobby_mode_card")
        if mode_roi:
            mode_crop = crop_roi(frame, mode_roi)
            if mode_crop.size > 0 and mode_crop.shape[0] < 180:
                scale = max(2.0, 220.0 / max(1, mode_crop.shape[0]))
                mode_crop = cv2.resize(
                    mode_crop,
                    (int(mode_crop.shape[1] * scale), int(mode_crop.shape[0] * scale)),
                    interpolation=cv2.INTER_CUBIC,
                )
            lines = self.vision.read_lines(mode_crop, min_score=0.45, preprocess_mode="default")
            mode_text = " ".join(txt for txt, _ in lines)
            raw_lines = [txt for txt, _ in lines]

            # Bright-text pass only when default missed or omitted team/ranked/map info
            if not mode_text or not self._has_complete_lobby_fields(mode_text):
                bright_lines = self.vision.read_lines(mode_crop, min_score=0.45, preprocess_mode="bright_text")
                if bright_lines:
                    bright_text = " ".join(txt for txt, _ in bright_lines)
                    mode_text = f"{mode_text} | {bright_text}".strip(" |")
                    raw_lines.extend(txt for txt, _ in bright_lines)

            if mode_text:
                self._parse_mode_text(mode_text, raw_lines=raw_lines, preserve_existing=bool(self.map_name))

    def _has_complete_lobby_fields(self, text: str) -> bool:
        upper = text.upper()
        has_persp = any(p in upper for p in self.profile.get("perspective_modes", []))
        has_digit = bool(_TEAM_DIGIT_RE.search(upper))
        has_ranked = contains_any_keyword(
            text,
            ["xếp hạng", "xep hang", "ranked", "không xếp hạng", "khong xep hang", "unranked"],
            score_cutoff=78.0,
        )
        has_map = bool(fuzzy_match_dict(text, self.profile.get("maps", {}), score_cutoff=76.0))
        return has_persp and has_digit and has_ranked and has_map

    def _read_match_teammates(self, frame: np.ndarray) -> None:
        assert self.vision is not None
        if self.team_mode == "Solo" or self.max_team_size == 1:
            self.team_count = 1
            self._pending_team_count = None
            self._pending_team_count_streak = 0
            return

        roi = self.get_roi("match_teammates")
        if not roi:
            return
        crop = crop_roi(frame, roi)
        if crop.size == 0:
            return

        # Upscale narrow left teammate panel to >=360px wide so tiny 8-10px player names read crisply
        ch, cw = crop.shape[:2]
        if cw < 360:
            scale = max(2.0, 360.0 / max(1, cw))
            ocr_crop = cv2.resize(
                crop,
                (int(round(cw * scale)), int(round(ch * scale))),
                interpolation=cv2.INTER_CUBIC,
            )
        else:
            ocr_crop = crop

        candidate: Optional[int] = None
        if hasattr(self.vision, "read_boxes"):
            boxed = self.vision.read_boxes(ocr_crop, min_score=0.50, preprocess_mode="bright_text")
            if isinstance(boxed, list):
                candidate = self._count_teammate_rows_from_boxes(boxed, roi)
            else:
                candidate = self._count_teammate_rows_from_lines(
                    self.vision.read_lines(ocr_crop, min_score=0.55, preprocess_mode="bright_text")
                )
        else:
            candidate = self._count_teammate_rows_from_lines(
                self.vision.read_lines(ocr_crop, min_score=0.55, preprocess_mode="bright_text")
            )

        if candidate is not None:
            self._update_team_count_stable(candidate)

    def _is_teammate_noise(self, txt: str, score: float, fx1: float = 0.02) -> bool:
        cleaned = txt.strip()
        if not cleaned or "/" in cleaned or cleaned.isdigit():
            return True
        if _DISTANCE_MARKER_RE.match(cleaned):
            return True
        alnum = re.sub(r"[^0-9A-Za-zÀ-ỹ]+", "", cleaned)
        if len(alnum) < 2 or alnum.isdigit():
            return True
        if len(alnum) == 2 and (score < 0.68 or fx1 > 0.060):
            return True
        if contains_any_keyword(cleaned, _TEAMMATE_CONTROL_NOISE, score_cutoff=82.0):
            return True
        return False

    def _count_teammate_rows_from_boxes(
        self,
        boxed: list[tuple[str, float, tuple[float, float, float, float]]],
        roi: list[float],
    ) -> Optional[int]:
        """Filter by teammate HUD geometry, cluster same-row split boxes, and select the contiguous stack."""
        rx1, ry1, rx2, ry2 = roi
        rw = max(1e-6, rx2 - rx1)
        rh = max(1e-6, ry2 - ry1)

        valid_boxes: list[tuple[float, float, str]] = []  # (cy, fx1, text)
        for txt, score, (bx1, by1, _bx2, by2) in boxed:
            fx1 = rx1 + bx1 * rw
            fy1 = ry1 + by1 * rh
            fy2 = ry1 + by2 * rh
            fh = fy2 - fy1
            # Real PUBG teammate name bars are ~1.2%-4.5% of frame height (rejects 3D map text & jump button)
            if fh < 0.010 or fh > 0.049:
                continue
            if fx1 > 0.095:
                continue
            if self._is_teammate_noise(txt, score, fx1):
                continue
            valid_boxes.append(((fy1 + fy2) * 0.5, fx1, txt.strip()))

        if not valid_boxes:
            return None

        # Cluster boxes on the same horizontal row (e.g. "Kirito" + "Hoàng" split horizontally -> 1 player)
        valid_boxes.sort(key=lambda item: item[0])
        rows: list[tuple[float, list[str]]] = []
        for cy, _fx1, txt in valid_boxes:
            if rows and abs(cy - rows[-1][0]) <= 0.026:
                prev_cy, prev_txts = rows[-1]
                prev_txts.append(txt)
                # Update running mean y
                rows[-1] = ((prev_cy * (len(prev_txts) - 1) + cy) / len(prev_txts), prev_txts)
            else:
                rows.append((cy, [txt]))

        # Filter merged row text against multi-word HUD noise
        clean_row_ys = [
            cy
            for cy, txts in rows
            if not contains_any_keyword(" ".join(txts), _TEAMMATE_CONTROL_NOISE, score_cutoff=82.0)
        ]
        if not clean_row_ys:
            return None

        # Partition into contiguous vertical teammate stacks (rejects far-away stray labels)
        stacks: list[list[float]] = []
        for cy in clean_row_ys:
            if stacks and (cy - stacks[-1][-1]) <= 0.115:
                stacks[-1].append(cy)
            else:
                stacks.append([cy])

        # Prefer largest stack; tie-break by proximity to typical teammate band (y ~ 0.34)
        best_stack = max(
            stacks,
            key=lambda st: (len(st), -abs((sum(st) / len(st)) - 0.34)),
        )
        return max(1, min(self.max_team_size, len(best_stack)))

    def _count_teammate_rows_from_lines(self, lines: list[tuple[str, float]]) -> Optional[int]:
        players = [
            txt
            for txt, score in lines
            if len(txt.strip()) >= 3 and not self._is_teammate_noise(txt, score, fx1=0.02)
        ]
        if not players:
            return None
        return max(1, min(self.max_team_size, len(players)))

    def _update_team_count_stable(self, candidate: int) -> None:
        """Asymmetric hysteresis + match lock so Squad 2/4 never jumps on transient OCR drops/noise."""
        candidate = max(1, min(self.max_team_size, candidate))
        self._team_count_samples.append(candidate)
        if len(self._team_count_samples) > 20:
            self._team_count_samples.pop(0)

        if self.team_count is None:
            self.team_count = candidate
            self._pending_team_count = None
            self._pending_team_count_streak = 0
        elif candidate == self.team_count:
            self._pending_team_count = None
            self._pending_team_count_streak = 0
            if self._team_count_samples.count(self.team_count) >= 6:
                self._team_count_locked = True
        else:
            if self._pending_team_count == candidate:
                self._pending_team_count_streak += 1
            else:
                self._pending_team_count = candidate
                self._pending_team_count_streak = 1

            # Missing a teammate on bright sky/snow is far more common than a false extra row
            if self._team_count_locked:
                required = 6
            elif candidate > self.team_count:
                required = 2
            else:
                required = 4

            if self._pending_team_count_streak >= required:
                self.team_count = candidate
                self._pending_team_count = None
                self._pending_team_count_streak = 0
                self._team_count_locked = False

        if self.team_count is not None and self.team_count >= 3 and not self.team_mode:
            self.max_team_size = 4
            self.team_mode = "Squad"

    def _apply_lobby_team_mode(self, mode_name: str, max_size: int) -> None:
        """Apply Lobby team mode with 2-frame anti-flicker once established."""
        if (
            not self.team_mode
            or self._allow_instant_team_switch
            or mode_name == self.team_mode
        ):
            self.team_mode = mode_name
            self.max_team_size = max_size
            self._pending_team_mode = ""
            self._allow_instant_team_switch = False
            return

        if self._pending_team_mode == mode_name:
            self.team_mode = mode_name
            self.max_team_size = max_size
            self._pending_team_mode = ""
        else:
            self._pending_team_mode = mode_name

    def _extract_team_size_from_lobby(self, text: str, raw_lines: Optional[list[str]]) -> Optional[int]:
        """Extract team size (1/2/4) from Lobby mode card top row (`TPP | 4`), avoiding map-row digits."""
        if raw_lines:
            # Inspect perspective-bearing lines first (optionally paired with a trailing standalone digit line)
            for idx, line in enumerate(raw_lines):
                up = line.upper()
                if any(p in up for p in ("TPP", "FPP", "TP", "FP")):
                    probe = up
                    if idx + 1 < len(raw_lines):
                        nxt = raw_lines[idx + 1].strip()
                        if nxt.isdigit() and len(nxt) <= 2:
                            probe = f"{up} {nxt}"
                    m = _TEAM_DIGIT_RE.search(probe)
                    if m:
                        return int(m.group(1))

        m = _TEAM_DIGIT_RE.search(text.upper())
        if m:
            return int(m.group(1))

        if raw_lines and any(p in text.upper() for p in self.profile.get("perspective_modes", [])):
            for line in raw_lines:
                cleaned = line.strip()
                if cleaned in ("1", "2", "4"):
                    return int(cleaned)
                if cleaned.isdigit() and len(cleaned) == 2 and cleaned[-1] in ("1", "2", "4"):
                    return int(cleaned[-1])
        return None

    def _parse_mode_text(
        self,
        text: str,
        raw_lines: Optional[list[str]] = None,
        preserve_existing: bool = False,
        lock_ranked: bool = False,
    ) -> None:
        in_lobby_like = self.scene in ("LOBBY", "MATCHMAKING")
        play_modes = self.profile.get("play_modes", {})
        if play_modes:
            matched_play = fuzzy_match_dict(text, play_modes, score_cutoff=76.0)
            if matched_play and (in_lobby_like or not preserve_existing or not self.play_mode):
                self.play_mode = matched_play

        maps = self.profile.get("maps", {})
        matched_map = fuzzy_match_dict(text, maps, score_cutoff=76.0)
        prev_map = self.map_name
        map_changed = False
        if matched_map and (
            in_lobby_like
            or not preserve_existing
            or not self.map_name
            or self.scene not in ("LOADING", "LOADING_MATCH", "RETURNING_LOBBY")
        ):
            map_changed = bool(prev_map and matched_map != prev_map)
            self.map_name = matched_map
            if self.play_mode == "Training" and matched_map != "Training Grounds":
                self.play_mode = "Classic"

        # Event detection: never keep an old event stuck after changing maps in Lobby
        matched_event = self._match_themed_event(text, score_cutoff=80.0)
        event_kws = self.profile.get("event_keywords", [])
        found_event = bool(matched_event) or (bool(event_kws) and contains_any_keyword(text, event_kws, score_cutoff=80.0))
        if matched_event:
            self.event_name = matched_event
            self.is_themed_event = True
        elif found_event:
            self.is_themed_event = True
            if map_changed:
                self.event_name = ""
        elif map_changed or not preserve_existing:
            self.is_themed_event = False
            self.event_name = ""

        if not lock_ranked or not self.ranked_label:
            detected_ranked = _detect_ranked_label(text)
            if detected_ranked:
                self.ranked_label = detected_ranked
            elif map_changed or not preserve_existing:
                self.ranked_label = ""

        if not matched_map and raw_lines:
            fallback_map = self._extract_dynamic_map_label(raw_lines)
            if fallback_map:
                if prev_map and fallback_map != prev_map:
                    self.is_themed_event = False
                    self.event_name = ""
                self.map_name = fallback_map

        # Remove "Tắt Lấp Đầy Đội" before matching team mode so "Đội" never false-triggers "Duo"
        cleaned_team_text = _AUTO_MATCH_NOISE_RE.sub(" ", text)
        upper = text.upper()
        for p_mode in self.profile.get("perspective_modes", []):
            if p_mode in upper:
                self.perspective = p_mode
                break

        # PUBG Mobile VN lobby mode card shows e.g. "TPP | 4", "TPP4", or "TPP | 2 4"
        extracted_size = self._extract_team_size_from_lobby(text, raw_lines)
        if extracted_size is not None:
            mode_name = _SIZE_TO_MODE.get(extracted_size, self.team_mode)
            if in_lobby_like:
                self._apply_lobby_team_mode(mode_name, extracted_size)
            else:
                self.max_team_size = extracted_size
                self.team_mode = mode_name
        else:
            team_modes = self.profile.get("team_modes", {})
            team_alias_map = {k: v.get("aliases", []) for k, v in team_modes.items()}
            matched_team = fuzzy_match_dict(cleaned_team_text, team_alias_map, score_cutoff=82.0)
            if matched_team:
                size = int(team_modes[matched_team].get("max_size", 4))
                if in_lobby_like:
                    self._apply_lobby_team_mode(matched_team, size)
                else:
                    self.team_mode = matched_team
                    self.max_team_size = size

        if in_lobby_like:
            ratio_match = _SQUAD_COUNT_RE.search(cleaned_team_text)
            if ratio_match:
                cur_n, max_n = int(ratio_match.group(1)), int(ratio_match.group(2))
                if max_n in (2, 4) and cur_n <= max_n:
                    self.max_team_size = max_n
                    self.team_count = cur_n

    @staticmethod
    def _extract_dynamic_map_label(raw_lines: list[str]) -> str:
        """Fallback parser extracting an unlisted map/mode name from lobby_mode_card lines."""
        ignore = (
            "lấp đầy đội",
            "lập đầy đội",
            "lap day doi",
            "auto-matching",
            "tpp",
            "fpp",
            "cổ điển",
            "co dien",
            "c dien",
            "c din",
            "ca din",
            "classic",
            "không xếp hạng",
            "khong xep hang",
            "xếp hạng",
            "xep hang",
            "xp hang",
            "unranked",
            "ranked",
        )
        for line in reversed(raw_lines):
            stripped_line = _AUTO_MATCH_NOISE_RE.sub(" ", line)
            for segment in reversed(re.split(r"[|\-/]", stripped_line)):
                cleaned = segment.strip(" <>•:")
                if len(cleaned) < 3 or cleaned.isdigit():
                    continue
                if sum(1 for ch in cleaned if ch.isalpha()) < 3:
                    continue
                if contains_any_keyword(cleaned, ignore, score_cutoff=78.0):
                    continue
                return cleaned[:40]
        return ""

    def _format_state(self, device_tag: str) -> str:
        scene_label = translate_pubg_scene(self.scene, self.language)
        if not scene_label:
            return translate_playing_state(self.language, device_tag)

        # Transitional / browsing scenes display cleanly without stale match/map details
        if self.scene in ("LAUNCHING", "MODE_SELECT", "RETURNING_LOBBY"):
            return scene_label

        if self.scene == "MATCH_RESULTS" and self.result_placement:
            scene_label = f"{scene_label} ({self.result_placement})"

        parts: list[str] = [scene_label]
        display_play = translate_pubg_play_mode(self.play_mode, self.language) if self.play_mode else ""
        display_map = translate_pubg_map(self.map_name, self.language) if self.map_name else ""
        display_event = translate_pubg_event(self.event_name, self.language) if self.event_name else ""
        event_fallback = translate_pubg_event_fallback(self.language)
        display_ranked = translate_pubg_ranked(self.ranked_label, self.language) if self.ranked_label else ""

        def build_mode_segment(include_play_mode: bool) -> str:
            mode_parts: list[str] = []
            if (
                include_play_mode
                and display_play
                and display_play.lower() not in (display_map or "").lower()
                and self.play_mode.lower() not in (self.map_name or "").lower()
            ):
                mode_parts.append(display_play)
            if display_map:
                if display_event and display_event.lower() not in display_map.lower():
                    map_part = f"{display_map} ({display_event})"
                elif self.is_themed_event:
                    map_part = f"{display_map} ({event_fallback})"
                else:
                    map_part = display_map
                mode_parts.append(map_part)
            elif display_event:
                mode_parts.append(display_event)
            elif self.is_themed_event and mode_parts:
                mode_parts[-1] = f"{mode_parts[-1]} ({event_fallback})"
            if display_ranked:
                mode_parts.append(display_ranked)
            return " - ".join(mode_parts)

        tail_parts: list[str] = []
        if self.team_mode == "Solo":
            tail_parts.append("Solo")
        elif self.team_count is not None:
            label = self.team_mode or translate_pubg_team_fallback(self.language)
            tail_parts.append(f"{label} {self.team_count}/{self.max_team_size}")
        elif self.team_mode:
            tail_parts.append(self.team_mode)

        if self.perspective:
            tail_parts.append(self.perspective)

        if self.map_name or self.play_mode or self.event_name:
            mode_seg = build_mode_segment(include_play_mode=True)
            candidate = " • ".join([*parts, mode_seg, *tail_parts]) if mode_seg else " • ".join([*parts, *tail_parts])
            if len(candidate.encode("utf-8")) > 128 and display_play:
                mode_seg = build_mode_segment(include_play_mode=False)
                candidate = " • ".join([*parts, mode_seg, *tail_parts]) if mode_seg else " • ".join([*parts, *tail_parts])
            return candidate

        return " • ".join([*parts, *tail_parts])
