"""Deep state detector for Call of Duty: Mobile (VN / Global)."""

from __future__ import annotations

import re
from typing import Optional

import numpy as np

from core.metadata_resolver import GameMetadata
from core.vision import contains_any_keyword, crop_roi, fuzzy_match_dict, is_landscape
from detectors.base import BaseGameDetector, PresenceOutput


_SCORE_OR_TIMER_RE = re.compile(r"\b\d{1,3}\s*[:\-]\s*\d{1,3}\b")


class CodmDetector(BaseGameDetector):
    """Detects Home, Mode Select, MP/BR Lobby, Ranked, BR Map, Perspective, and In-Match."""

    def __init__(self, vision=None, profile_name: str = "codm") -> None:
        super().__init__(vision=vision, profile_name=profile_name)
        self.scene: str = "UNKNOWN"
        self.main_mode: str = ""
        self.map_name: str = ""
        self.is_ranked: bool = False
        self.perspective: str = ""
        self.subtitle: str = ""

    @property
    def is_settled_in_match(self) -> bool:
        return self.scene == "IN_MATCH"

    def reset(self) -> None:
        self.scene = "UNKNOWN"
        self.main_mode = ""
        self.map_name = ""
        self.is_ranked = False
        self.perspective = ""
        self.subtitle = ""

    def analyze(
        self,
        frame: Optional[np.ndarray],
        meta: GameMetadata,
        device_tag: str = "",
    ) -> PresenceOutput:
        prev_scene = self.scene
        if self.vision is not None and is_landscape(frame):
            assert frame is not None
            self._update_from_frame(frame)

        reset_timer = prev_scene != "IN_MATCH" and self.scene == "IN_MATCH"
        return PresenceOutput(
            details=meta.name,
            state=self._format_state(device_tag),
            large_image=meta.icon_url,
            large_text=self.map_name or meta.name,
            small_text=device_tag,
            large_url=meta.store_url,
            reset_timer=reset_timer,
        )

    def _update_from_frame(self, frame: np.ndarray) -> None:
        assert self.vision is not None
        header_roi = self.get_roi("top_mode_header")
        header_text = ""
        if header_roi:
            header_crop = crop_roi(frame, header_roi)
            header_text = self.vision.read_text(header_crop, preprocess_mode="bright_text")
            if not header_text:
                header_text = self.vision.read_text(header_crop, preprocess_mode="default")

        matched_lobby_mode = fuzzy_match_dict(
            header_text,
            self.profile.get("lobby_modes", {}),
            score_cutoff=80.0,
        )

        start_roi = self.get_roi("start_btn")
        start_text = ""
        if start_roi:
            start_text = self.vision.read_text(crop_roi(frame, start_roi), preprocess_mode="default")
        has_start = contains_any_keyword(start_text, self.profile.get("lobby_keywords", []))

        if matched_lobby_mode or has_start:
            self.scene = "LOBBY"
            if matched_lobby_mode:
                self.main_mode = matched_lobby_mode
            self._read_lobby_details(frame)
            return

        if header_text and contains_any_keyword(header_text, self.profile.get("mode_select_keywords", [])):
            self.scene = "MODE_SELECT"
            return

        if header_text and contains_any_keyword(header_text, self.profile.get("home_keywords", [])):
            self.scene = "HOME"
            self.main_mode = ""
            self.map_name = ""
            self.is_ranked = False
            self.perspective = ""
            self.subtitle = ""
            return

        hud_roi = self.get_roi("match_hud")
        if hud_roi:
            hud_text = self.vision.read_text(crop_roi(frame, hud_roi), preprocess_mode="bright_text")
            if _SCORE_OR_TIMER_RE.search(hud_text) or contains_any_keyword(
                hud_text, self.profile.get("match_keywords", [])
            ):
                self.scene = "IN_MATCH"

    def _read_lobby_details(self, frame: np.ndarray) -> None:
        assert self.vision is not None
        summary_text = ""
        cards_text = ""

        summary_roi = self.get_roi("mode_summary")
        if summary_roi:
            summary_text = self.vision.read_text(crop_roi(frame, summary_roi), preprocess_mode="bright_text")
            if not summary_text:
                summary_text = self.vision.read_text(crop_roi(frame, summary_roi), preprocess_mode="default")

        cards_roi = self.get_roi("selected_cards")
        if cards_roi:
            cards_text = self.vision.read_text(crop_roi(frame, cards_roi), preprocess_mode="bright_text")

        combined = f"{summary_text} {cards_text}".strip()
        self.is_ranked = contains_any_keyword(combined, ["hạng", "hang", "ranked"], score_cutoff=80.0)

        upper = combined.upper()
        if "FPP" in upper:
            self.perspective = "FPP"
        elif "TPP" in upper:
            self.perspective = "TPP"
        else:
            self.perspective = ""

        matched_map = fuzzy_match_dict(combined, self.profile.get("br_maps", {}), score_cutoff=80.0)
        if matched_map:
            self.map_name = matched_map
            self.main_mode = "Battle Royale"
        elif contains_any_keyword(combined, ["battle royale", "sinh tồn thuần túy"], score_cutoff=80.0):
            self.main_mode = "Battle Royale"
        elif self.main_mode == "Multiplayer":
            self.map_name = ""

        if contains_any_keyword(summary_text, ["sinh tồn thuần túy", "sinh ton thuan tuy"], score_cutoff=80.0):
            self.subtitle = "Sinh tồn thuần túy"
        else:
            self.subtitle = ""

    def _format_state(self, device_tag: str) -> str:
        if self.scene == "HOME":
            return "Ở sảnh chính"
        if self.scene == "MODE_SELECT":
            return "Đang chọn chế độ chơi"

        parts: list[str] = []
        if self.scene == "LOBBY":
            parts.append("Ở sảnh")
        elif self.scene == "IN_MATCH":
            parts.append("Trong trận")
        else:
            return f"Đang chơi • {device_tag}" if device_tag else "Đang chơi trên Android"

        if self.main_mode:
            parts.append(self.main_mode)
        if self.map_name:
            parts.append(self.map_name)
        if self.is_ranked:
            parts.append("Đấu Hạng")
        if self.subtitle:
            parts.append(self.subtitle)
        if self.perspective:
            parts.append(self.perspective)
        return " • ".join(parts)
