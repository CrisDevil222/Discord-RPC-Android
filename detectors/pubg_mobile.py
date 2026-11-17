"""Deep state detector for PUBG Mobile variants (VN / Global / Flash / Beta)."""

from __future__ import annotations

import re
from typing import Optional

import cv2
import numpy as np

from core.metadata_resolver import GameMetadata
from core.vision import contains_any_keyword, crop_roi, fuzzy_match_dict, is_landscape
from detectors.base import BaseGameDetector, PresenceOutput


_SQUAD_COUNT_RE = re.compile(r"\b([1-4])\s*/\s*([1-4])\b")
_MATCHMAKING_TIMER_RE = re.compile(r"(?:^|\s)(0\d\s*:\s*\d{2})\b")
_LOADING_PCT_RE = re.compile(r"\b\d{1,3}\s*%")
_TEAM_DIGIT_RE = re.compile(
    r"\b(?:T\s*P\s*P|F\s*P\s*P|TPP|FPP|TP|FP)(?=\b|[0-9|/:])[^0-9]{0,14}[0-9]{0,2}([124])\b"
)
_AUTO_MATCH_NOISE_RE = re.compile(
    r"(?:tắt|bật|tat|bat)?\s*(?:lấp|lap|láp)?\s*(?:đầy|day|đấy|đây|dy)?\s*(?:đội|doi|đôi|dôi|b[oô]i|bor)|auto[-\s]*matching",
    re.IGNORECASE,
)
_SIZE_TO_MODE = {1: "Solo", 2: "Duo", 4: "Squad"}
_TEAMMATE_CONTROL_NOISE = (
    "tự động",
    "tu dong",
    "chạy",
    "liên tục",
    "bung dù",
    "độ cao",
    "tốc độ",
    "triệu hồi",
    "km/giờ",
    "tất cả",
    "mét",
    "chiến đấu",
)
_LOBBY_WATERMARK_NOISE = ("kho đồ", "xưởng", "huyết sắc", "mùa giải")


class PubgMobileDetector(BaseGameDetector):
    """Detects Lobby vs Loading vs In-Match, Game Mode, Map, Themed Event, Perspective, and Squad size."""

    def __init__(self, vision=None, profile_name: str = "pubg_mobile") -> None:
        super().__init__(vision=vision, profile_name=profile_name)
        self.scene: str = "UNKNOWN"
        self.play_mode: str = ""
        self.map_name: str = ""
        self.is_themed_event: bool = False
        self.ranked_label: str = ""
        self.team_mode: str = ""
        self.max_team_size: int = 4
        self.team_count: Optional[int] = None
        self._pending_team_count: Optional[int] = None
        self.perspective: str = ""
        self.match_locked: bool = False

    def reset(self) -> None:
        self.scene = "UNKNOWN"
        self.play_mode = ""
        self.map_name = ""
        self.is_themed_event = False
        self.ranked_label = ""
        self.team_mode = ""
        self.max_team_size = 4
        self.team_count = None
        self._pending_team_count = None
        self.perspective = ""
        self.match_locked = False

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
        if self.team_count is not None and self.max_team_size > 1:
            party_id = f"{meta.package}-{self.team_mode or 'team'}"
            party_size = [self.team_count, self.max_team_size]

        return PresenceOutput(
            details=meta.name,
            state=state_text,
            large_image=meta.icon_url,
            large_text=self.map_name or self.play_mode or meta.name,
            small_text=device_tag,
            large_url=meta.store_url,
            party_id=party_id,
            party_size=party_size,
            reset_timer=reset_timer,
        )

    def _update_state_from_frame(self, frame: np.ndarray) -> None:
        assert self.vision is not None

        if self._detect_lobby(frame):
            if self.scene != "LOBBY":
                self.team_count = None
                self._pending_team_count = None
            self.scene = "LOBBY"
            self.match_locked = False
            self._read_lobby_details(frame)
            return

        if self._detect_mode_select(frame):
            self.scene = "MODE_SELECT"
            self.match_locked = False
            return

        if self._detect_match(frame):
            self.scene = "IN_MATCH"
            self.match_locked = True
            self._read_match_watermark(frame)
            self._read_match_teammates(frame)
            return

        if self._detect_loading(frame):
            self.scene = "LOADING"
            return

    def _detect_lobby(self, frame: np.ndarray) -> bool:
        assert self.vision is not None
        roi = self.get_roi("lobby_start_btn")
        if not roi:
            return False
        crop = crop_roi(frame, roi)

        tmpl = self.get_template_path("lobby_start")
        if tmpl and self.vision.match_template(crop, tmpl) > 0:
            return True

        text = self.vision.read_text(crop, preprocess_mode="bright_text")
        if _LOADING_PCT_RE.search(text) or "utc" in text.lower():
            return False
        if contains_any_keyword(text, self.profile.get("lobby_keywords", [])):
            return True
        if _MATCHMAKING_TIMER_RE.search(text):
            return True
        return False

    def _detect_mode_select(self, frame: np.ndarray) -> bool:
        assert self.vision is not None
        roi = self.get_roi("mode_select_sidebar")
        if not roi:
            return False
        text = self.vision.read_text(crop_roi(frame, roi), preprocess_mode="default")
        if not text:
            text = self.vision.read_text(crop_roi(frame, roi), preprocess_mode="bright_text")
        return contains_any_keyword(text, self.profile.get("mode_select_keywords", []))

    def _detect_match(self, frame: np.ndarray) -> bool:
        assert self.vision is not None
        for roi_key in ("match_alive", "match_alive_alt"):
            roi = self.get_roi(roi_key)
            if not roi:
                continue
            crop = crop_roi(frame, roi)
            if roi_key == "match_alive":
                tmpl = self.get_template_path("match_alive_icon")
                if tmpl and self.vision.match_template(crop, tmpl) > 0:
                    return True

            text = self.vision.read_text(crop, preprocess_mode="default")
            if not text:
                text = self.vision.read_text(crop, preprocess_mode="bright_text")
            if contains_any_keyword(text, self.profile.get("match_keywords", [])):
                return True

        wm_roi = self.get_roi("match_map_watermark")
        if wm_roi:
            wm_crop = crop_roi(frame, wm_roi)
            wm_text = self.vision.read_text(wm_crop, preprocess_mode="bright_text")
            if not wm_text:
                wm_text = self.vision.read_text(wm_crop, preprocess_mode="default")
            if (
                wm_text
                and not contains_any_keyword(wm_text, _LOBBY_WATERMARK_NOISE, score_cutoff=80.0)
                and fuzzy_match_dict(wm_text, self.profile.get("maps", {}), score_cutoff=84.0)
            ):
                self._parse_mode_text(wm_text, preserve_existing=True, lock_ranked=True)
                return True
        return False

    def _read_match_watermark(self, frame: np.ndarray) -> None:
        assert self.vision is not None
        roi = self.get_roi("match_map_watermark")
        if not roi:
            return
        crop = crop_roi(frame, roi)
        text = self.vision.read_text(crop, preprocess_mode="bright_text")
        if not text:
            text = self.vision.read_text(crop, preprocess_mode="default")
        if text and not contains_any_keyword(text, _LOBBY_WATERMARK_NOISE, score_cutoff=80.0):
            self._parse_mode_text(text, preserve_existing=True, lock_ranked=True)

    def _detect_loading(self, frame: np.ndarray) -> bool:
        assert self.vision is not None
        roi = self.get_roi("loading_header")
        if not roi:
            return False
        crop = crop_roi(frame, roi)

        tmpl = self.get_template_path("loading_badge")
        if tmpl and self.vision.match_template(crop, tmpl) > 0:
            self._parse_mode_text(self.vision.read_text(crop, preprocess_mode="bright_text"), preserve_existing=True)
            return True

        text = self.vision.read_text(crop, preprocess_mode="bright_text")
        if not text:
            return False

        has_pct = bool(_LOADING_PCT_RE.search(text))
        is_loading = has_pct or contains_any_keyword(
            text, self.profile.get("loading_keywords", []), score_cutoff=88.0
        )
        if is_loading:
            self._parse_mode_text(text, preserve_existing=True, lock_ranked=True)
            return True
        return False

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
        if self.team_mode == "Solo":
            self.team_count = 1
            self._pending_team_count = None
            return

        roi = self.get_roi("match_teammates")
        if not roi:
            return
        crop = crop_roi(frame, roi)
        lines = self.vision.read_lines(crop, min_score=0.55, preprocess_mode="bright_text")
        players = [
            txt
            for txt, _ in lines
            if len(txt.strip()) >= 3
            and "/" not in txt
            and not txt.strip().isdigit()
            and not contains_any_keyword(txt, _TEAMMATE_CONTROL_NOISE, score_cutoff=80.0)
        ]
        if players:
            candidate = max(1, min(self.max_team_size, len(players)))
            if self.team_count is None:
                self.team_count = candidate
                self._pending_team_count = None
            elif candidate == self.team_count:
                self._pending_team_count = None
            elif self._pending_team_count == candidate:
                self.team_count = candidate
                self._pending_team_count = None
            else:
                self._pending_team_count = candidate

            if self.team_count >= 3 and not self.team_mode:
                self.max_team_size = 4
                self.team_mode = "Squad"

    def _parse_mode_text(
        self,
        text: str,
        raw_lines: Optional[list[str]] = None,
        preserve_existing: bool = False,
        lock_ranked: bool = False,
    ) -> None:
        play_modes = self.profile.get("play_modes", {})
        if play_modes and (not preserve_existing or not self.play_mode):
            matched_play = fuzzy_match_dict(text, play_modes, score_cutoff=76.0)
            if matched_play:
                self.play_mode = matched_play

        maps = self.profile.get("maps", {})
        matched_map = fuzzy_match_dict(text, maps, score_cutoff=76.0)
        if matched_map and (not preserve_existing or not self.map_name or self.scene != "LOADING"):
            self.map_name = matched_map

        event_kws = self.profile.get("event_keywords", [])
        if event_kws:
            found_event = contains_any_keyword(text, event_kws, score_cutoff=80.0)
            if found_event or not preserve_existing:
                self.is_themed_event = found_event

        if not lock_ranked or not self.ranked_label:
            if contains_any_keyword(text, ["khong xep", "không xếp", "unranked"], score_cutoff=80.0):
                self.ranked_label = "Không Xếp Hạng"
            elif contains_any_keyword(text, ["xếp hạng", "xep hang", "xp hang", "ranked"], score_cutoff=78.0):
                self.ranked_label = "Xếp Hạng"
            elif not preserve_existing:
                self.ranked_label = ""

        if not matched_map and raw_lines:
            fallback_map = self._extract_dynamic_map_label(raw_lines)
            if fallback_map:
                self.map_name = fallback_map

        # Remove "Tắt Lấp Đầy Đội" before matching team mode so "Đội" never false-triggers "Duo"
        cleaned_team_text = _AUTO_MATCH_NOISE_RE.sub(" ", text)
        team_modes = self.profile.get("team_modes", {})
        team_alias_map = {k: v.get("aliases", []) for k, v in team_modes.items()}
        matched_team = fuzzy_match_dict(cleaned_team_text, team_alias_map, score_cutoff=82.0)
        if matched_team:
            self.team_mode = matched_team
            self.max_team_size = int(team_modes[matched_team].get("max_size", 4))

        upper = text.upper()
        for p_mode in self.profile.get("perspective_modes", []):
            if p_mode in upper:
                self.perspective = p_mode
                break

        # PUBG Mobile VN lobby mode card shows e.g. "TPP | 4" or standalone "1"/"2"/"4" line
        digit_match = _TEAM_DIGIT_RE.search(upper)
        if digit_match:
            size = int(digit_match.group(1))
            self.max_team_size = size
            self.team_mode = _SIZE_TO_MODE.get(size, self.team_mode)
        elif raw_lines:
            for line in raw_lines:
                cleaned = line.strip()
                if cleaned in ("1", "2", "4"):
                    size = int(cleaned)
                    self.max_team_size = size
                    self.team_mode = _SIZE_TO_MODE.get(size, self.team_mode)
                    break

        ratio_match = _SQUAD_COUNT_RE.search(text)
        if ratio_match:
            cur_n, max_n = int(ratio_match.group(1)), int(ratio_match.group(2))
            self.max_team_size = max_n
            self.team_count = min(cur_n, max_n)

    @staticmethod
    def _extract_dynamic_map_label(raw_lines: list[str]) -> str:
        """Fallback parser extracting an unlisted map/mode name from lobby_mode_card lines."""
        ignore = (
            "lập đầy đội",
            "auto-matching",
            "tpp",
            "fpp",
            "cổ điển",
            "classic",
            "không xếp hạng",
            "xếp hạng",
            "unranked",
            "ranked",
        )
        for line in reversed(raw_lines):
            for segment in reversed(re.split(r"[|\-/]", line)):
                cleaned = segment.strip(" <>•:")
                if len(cleaned) < 3 or cleaned.isdigit():
                    continue
                if contains_any_keyword(cleaned, ignore, score_cutoff=82.0):
                    continue
                return cleaned[:40]
        return ""

    def _format_state(self, device_tag: str) -> str:
        parts: list[str] = []
        if self.scene == "LOBBY":
            parts.append("Ở sảnh")
        elif self.scene == "MODE_SELECT":
            parts.append("Đang chọn bản đồ")
        elif self.scene == "LOADING":
            parts.append("Đang vào trận")
        elif self.scene == "IN_MATCH":
            parts.append("Trong trận")
        else:
            return f"Đang chơi • {device_tag}" if device_tag else "Đang chơi trên Android"

        if self.map_name or self.play_mode:
            mode_parts: list[str] = []
            if self.play_mode and self.play_mode.lower() not in (self.map_name or "").lower():
                mode_parts.append(self.play_mode)
            if self.map_name:
                map_part = f"{self.map_name} (Sự kiện)" if self.is_themed_event else self.map_name
                mode_parts.append(map_part)
            elif self.is_themed_event:
                mode_parts[-1] = f"{mode_parts[-1]} (Sự kiện)"
            if self.ranked_label:
                mode_parts.append(self.ranked_label)
            parts.append(" - ".join(mode_parts))

        if self.team_mode == "Solo":
            parts.append("Solo")
        elif self.team_count is not None:
            label = self.team_mode or "Team"
            parts.append(f"{label} {self.team_count}/{self.max_team_size}")
        elif self.team_mode:
            parts.append(self.team_mode)

        if self.perspective:
            parts.append(self.perspective)

        return " • ".join(parts)
