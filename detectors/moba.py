"""Deep state detector for MOBA games (Liên Quân, Honor of Kings, MLBB) with persistent rank cache."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

import numpy as np

from core.config import BASE_DIR
from core.metadata_resolver import GameMetadata
from core.vision import contains_any_keyword, crop_roi, fuzzy_match_dict, is_landscape
from detectors.base import BaseGameDetector, PresenceOutput


_DIVISION_RE = re.compile(r"\b(IV|III|II|I|V)(?=\b|\d)")
_GLUED_DIVISION_RE = re.compile(r"[A-Za-zÀ-ỹ.](IV|III|II|I|V)(?=\b|\d)")
_STARS_RE = re.compile(r"(?:[x×*★+]\s*(\d{1,3})|(\d{1,3})\s*(?:★|sao|stars?))", re.IGNORECASE)
_GLUED_DIV_STAR_RE = re.compile(r"(?:IV|III|II|I|V)(\d{1,3})\b")
_TRAILING_NUM_RE = re.compile(r"\b(\d{1,3})\b")
_SCOREBOARD_RE = re.compile(r"\b\d{1,2}\s*[:\-]\s*\d{1,2}\b")


def extract_rank_from_text(
    text: str,
    ranks_cfg: list[dict[str, Any]],
    allow_trailing_num: bool = True,
) -> Optional[str]:
    """Parse rank tier, optional Roman division, and star count from OCR text."""
    if not text.strip() or not ranks_cfg:
        return None

    alias_map = {str(r["name"]): [str(a) for a in r.get("aliases", [])] for r in ranks_cfg}
    tier = fuzzy_match_dict(text, alias_map, score_cutoff=76.0)
    if not tier:
        return None

    stars: Optional[str] = None
    star_match = _STARS_RE.search(text)
    if star_match:
        stars = star_match.group(1) or star_match.group(2)

    division = ""
    div_match = _DIVISION_RE.search(text) or _GLUED_DIVISION_RE.search(text)
    if div_match:
        division = div_match.group(1)

    if not stars:
        glued_star = _GLUED_DIV_STAR_RE.search(text)
        if glued_star:
            stars = glued_star.group(1)
        elif allow_trailing_num:
            # Handle cases where the star icon graphic isn't read as '★' (e.g., "Cao Thủ 25")
            nums = _TRAILING_NUM_RE.findall(text)
            if nums:
                stars = nums[-1]

    if division and stars:
        return f"{tier} {division} • {stars}★"
    if stars:
        return f"{tier} {stars}★"
    if division:
        return f"{tier} {division}"
    return tier


def _clean_dynamic_mode(
    lines: list[tuple[str, float]],
    ignore_words: list[str],
    min_score: float = 0.72,
) -> str:
    """Extract a clean mode title from OCR lines when no static mode dictionary matched."""
    for raw_text, score in lines:
        if score < min_score:
            continue
        cleaned = raw_text.strip(" <>•|-[]:")
        if len(cleaned) < 3 or cleaned.isdigit():
            continue
        if ignore_words and contains_any_keyword(cleaned, ignore_words, score_cutoff=82.0):
            continue
        return cleaned[:48]
    return ""


class MobaDetector(BaseGameDetector):
    """Detects Lobby, Pick/Loading, In-Match, Game Mode, and caches Rank + Stars."""

    def __init__(self, vision=None, profile_name: str = "lien_quan", cache_dir: Path | None = None) -> None:
        super().__init__(vision=vision, profile_name=profile_name)
        self.cache_dir = cache_dir or (BASE_DIR / "cache")
        self.rank_cache_file = self.cache_dir / "moba_ranks.json"
        self.scene: str = "UNKNOWN"
        self.current_mode: str = ""
        self.cached_rank: str = self._load_cached_rank()

    @property
    def is_settled_in_match(self) -> bool:
        return self.scene == "IN_MATCH"

    def reset(self) -> None:
        self.scene = "UNKNOWN"
        self.current_mode = ""

    def _load_cached_rank(self) -> str:
        if not self.rank_cache_file.exists():
            return ""
        try:
            with self.rank_cache_file.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            return str(data.get(self.profile_name, "")) if isinstance(data, dict) else ""
        except (OSError, json.JSONDecodeError):
            return ""

    def _save_cached_rank(self, rank_text: str) -> None:
        if not rank_text or rank_text == self.cached_rank:
            return
        self.cached_rank = rank_text
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        existing: dict[str, Any] = {}
        if self.rank_cache_file.exists():
            try:
                with self.rank_cache_file.open("r", encoding="utf-8") as handle:
                    loaded = json.load(handle)
                if isinstance(loaded, dict):
                    existing = loaded
            except (OSError, json.JSONDecodeError):
                existing = {}
        existing[self.profile_name] = rank_text
        with self.rank_cache_file.open("w", encoding="utf-8") as handle:
            json.dump(existing, handle, ensure_ascii=False, indent=2)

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
            large_text=meta.name,
            small_text=self.cached_rank or device_tag,
            large_url=meta.store_url,
            reset_timer=reset_timer,
        )

    def _update_from_frame(self, frame: np.ndarray) -> None:
        assert self.vision is not None

        if self._detect_lobby(frame):
            if self.scene == "LOBBY":
                self._try_update_rank_from_frame(frame, getattr(self, "_last_header_text", ""))
            return

        if self._detect_match(frame):
            self.scene = "IN_MATCH"
            return

        if self._detect_pick_or_loading(frame):
            self.scene = "PICK_LOADING"

    def _detect_match(self, frame: np.ndarray) -> bool:
        assert self.vision is not None
        roi = self.get_roi("match_scoreboard")
        if not roi:
            return False
        crop = crop_roi(frame, roi)

        tmpl = self.get_template_path("match_hud")
        if tmpl and self.vision.match_template(crop, tmpl) > 0:
            return True

        text = self.vision.read_text(crop, preprocess_mode="bright_text")
        if _SCOREBOARD_RE.search(text):
            return True
        return contains_any_keyword(text, self.profile.get("match_keywords", []))

    def _detect_pick_or_loading(self, frame: np.ndarray) -> bool:
        assert self.vision is not None
        roi = self.get_roi("loading_header")
        if not roi:
            return False
        crop = crop_roi(frame, roi)
        text = self.vision.read_text(crop, preprocess_mode="bright_text")
        if not text:
            return False

        matched_mode = fuzzy_match_dict(text, self.profile.get("modes", {}), score_cutoff=80.0)
        if matched_mode:
            self.current_mode = matched_mode
            return True

        return contains_any_keyword(text, self.profile.get("pick_keywords", []))

    def _detect_lobby(self, frame: np.ndarray) -> bool:
        assert self.vision is not None
        header_lines: list[tuple[str, float]] = []
        header_roi = self.get_roi("lobby_mode_header")
        if header_roi:
            header_crop = crop_roi(frame, header_roi)
            header_lines = self.vision.read_lines(header_crop, min_score=0.50, preprocess_mode="bright_text")
            if not header_lines:
                header_lines = self.vision.read_lines(header_crop, min_score=0.50, preprocess_mode="default")
        header_text = " ".join(txt for txt, _ in header_lines)
        self._last_header_text = header_text

        # 1. Mode Picker screen ("< Chọn", MLBB "Tổng Quan Chiến Trận", etc.)
        mode_select_kws = self.profile.get("mode_select_keywords", ["chọn", "chon", "select"])
        if header_text and contains_any_keyword(header_text, mode_select_kws, score_cutoff=84.0):
            if self._try_detect_mode_picker_choice(frame):
                return True
            self.scene = "MODE_SELECT"
            self.current_mode = ""
            return True

        btn_text = ""
        is_room_lobby = False
        home_kws = self.profile.get("home_keywords", ["chọn chế độ", "chon che do"])
        if header_text and contains_any_keyword(header_text, home_kws, score_cutoff=82.0):
            self.scene = "HOME"
            self.current_mode = ""
            return True

        btn_roi = self.get_roi("lobby_start_btn")
        if btn_roi:
            btn_crop = crop_roi(frame, btn_roi)
            tmpl = self.get_template_path("lobby_anchor")
            if tmpl and self.vision.match_template(btn_crop, tmpl) > 0:
                is_room_lobby = True
            else:
                btn_text = self.vision.read_text(btn_crop, preprocess_mode="bright_text")
                # 2. Main Home Screen
                if contains_any_keyword(btn_text, home_kws, score_cutoff=80.0):
                    self.scene = "HOME"
                    self.current_mode = ""
                    return True
                is_room_lobby = contains_any_keyword(btn_text, self.profile.get("lobby_keywords", []))

        # 3. Active Mode Room Lobby (e.g., Đấu hạng, Đấu tổ hợp, Đấu Đỉnh Cao...)
        if header_text:
            matched_mode = fuzzy_match_dict(header_text, self.profile.get("modes", {}), score_cutoff=80.0)
            if matched_mode:
                self.scene = "LOBBY"
                self.current_mode = matched_mode
                return True
            if is_room_lobby:
                dynamic_mode = _clean_dynamic_mode(
                    header_lines,
                    ignore_words=self.profile.get("ignore_header_words", []),
                )
                if dynamic_mode:
                    self.scene = "LOBBY"
                    self.current_mode = dynamic_mode
                elif btn_text and contains_any_keyword(btn_text, ["đấu hạng", "đấu thường", "chọn chế độ"], score_cutoff=80.0):
                    self.scene = "HOME"
                    self.current_mode = ""
                    return True
                else:
                    self.scene = "LOBBY"
                return True

        if is_room_lobby:
            if btn_text and contains_any_keyword(btn_text, ["đấu hạng", "đấu thường"], score_cutoff=80.0):
                self.scene = "HOME"
                self.current_mode = ""
            else:
                self.scene = "LOBBY"
            return True

        return False

    def _try_detect_mode_picker_choice(self, frame: np.ndarray) -> bool:
        assert self.vision is not None
        picker_btn_roi = self.get_roi("mode_picker_start_btn")
        picker_title_roi = self.get_roi("mode_picker_title")
        if not picker_btn_roi or not picker_title_roi:
            return False

        btn_text = self.vision.read_text(crop_roi(frame, picker_btn_roi), preprocess_mode="bright_text")
        if not contains_any_keyword(btn_text, ["bắt đầu", "tạm đóng", "start"], score_cutoff=80.0):
            return False

        title_lines = self.vision.read_lines(crop_roi(frame, picker_title_roi), min_score=0.50, preprocess_mode="bright_text")
        if not title_lines:
            title_lines = self.vision.read_lines(crop_roi(frame, picker_title_roi), min_score=0.50, preprocess_mode="default")
        title_text = " ".join(txt for txt, _ in title_lines)
        matched = fuzzy_match_dict(title_text, self.profile.get("modes", {}), score_cutoff=80.0)
        if matched:
            self.scene = "MODE_SELECT"
            self.current_mode = matched
            return True

        dynamic = _clean_dynamic_mode(
            [(title_text, max((s for _, s in title_lines), default=0.0))],
            ignore_words=self.profile.get("ignore_header_words", []),
        )
        if dynamic:
            self.scene = "MODE_SELECT"
            self.current_mode = dynamic
            return True
        return False

    def _try_update_rank_from_frame(self, frame: np.ndarray, header_text: str = "") -> None:
        assert self.vision is not None
        ranks_cfg = self.profile.get("ranks", [])
        rank_tier_from_tmpl: Optional[str] = None

        badge_roi = self.get_roi("rank_badge")
        ranks_dir = self.get_template_path("ranks_dir")
        if badge_roi and ranks_dir:
            badge_crop = crop_roi(frame, badge_roi)
            rank_tier_from_tmpl, _ = self.vision.match_best_template_in_dir(badge_crop, ranks_dir)

        text_roi = self.get_roi("rank_text")
        if text_roi:
            text_crop = crop_roi(frame, text_roi)
            rank_text = self.vision.read_text(text_crop, preprocess_mode="default")
            if not rank_text:
                rank_text = self.vision.read_text(text_crop, preprocess_mode="bright_text")
            parsed = extract_rank_from_text(rank_text, ranks_cfg)
            if parsed:
                self._save_cached_rank(parsed)
                return

            if rank_tier_from_tmpl:
                star_match = _STARS_RE.search(rank_text)
                stars = (star_match.group(1) or star_match.group(2)) if star_match else ""
                combined = f"{rank_tier_from_tmpl} {stars}★" if stars else rank_tier_from_tmpl
                self._save_cached_rank(combined)
                return

        if header_text:
            parsed_header = extract_rank_from_text(header_text, ranks_cfg, allow_trailing_num=False)
            if parsed_header:
                self._save_cached_rank(parsed_header)
                return

        if rank_tier_from_tmpl:
            self._save_cached_rank(rank_tier_from_tmpl)

    def _format_state(self, device_tag: str) -> str:
        mode_part = self.current_mode
        if self.cached_rank and (not mode_part or "hạng" in mode_part.lower() or "rank" in mode_part.lower()):
            mode_with_rank = f"{mode_part} ({self.cached_rank})" if mode_part else self.cached_rank
        else:
            mode_with_rank = mode_part

        if self.scene == "HOME":
            return f"Ở sảnh chính • Rank: {self.cached_rank}" if self.cached_rank else "Ở sảnh chính"
        if self.scene == "MODE_SELECT":
            return f"Đang chọn chế độ • {mode_with_rank}" if mode_part else "Đang chọn chế độ chơi"
        if self.scene == "LOBBY":
            return f"Ở sảnh • {mode_with_rank}" if mode_with_rank else "Ở sảnh"
        if self.scene == "PICK_LOADING":
            return f"{mode_with_rank} • Đang chọn tướng / Tải trận" if mode_with_rank else "Đang chọn tướng / Tải trận"
        if self.scene == "IN_MATCH":
            return f"{mode_with_rank} • Đang trong trận" if mode_with_rank else "Đang trong trận"

        if self.cached_rank:
            return f"Rank: {self.cached_rank} • {device_tag}" if device_tag else f"Rank: {self.cached_rank}"
        return f"Đang chơi • {device_tag}" if device_tag else "Đang chơi trên Android"
