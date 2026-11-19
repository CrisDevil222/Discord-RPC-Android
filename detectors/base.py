"""Base classes and data models for game state detectors."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import numpy as np

from core.config import resolve_resource_path
from core.i18n import normalize_language
from core.metadata_resolver import GameMetadata
from core.vision import VisionEngine


@dataclass
class PresenceOutput:
    """Normalized Rich Presence output produced by a game detector."""

    details: str
    state: str
    large_image: str = ""
    large_text: str = ""
    small_image: str = ""
    small_text: str = ""
    large_url: str = ""
    party_id: str = ""
    party_size: Optional[list[int]] = None
    reset_timer: bool = False


class BaseGameDetector(ABC):
    """Abstract base detector for a game or game family."""

    def __init__(
        self,
        vision: Optional[VisionEngine] = None,
        profile_name: str = "",
        language: str = "en",
    ) -> None:
        self.vision = vision
        self.profile_name = profile_name
        self.language = normalize_language(language)
        self.profile: dict[str, Any] = self._load_profile(profile_name) if profile_name else {}

    @staticmethod
    def _load_profile(profile_name: str) -> dict[str, Any]:
        path = resolve_resource_path(Path("profiles") / f"{profile_name}.json")
        if not path.exists():
            return {}
        try:
            with path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def get_roi(self, name: str) -> Optional[list[float]]:
        rois = self.profile.get("rois", {})
        roi = rois.get(name)
        return roi if isinstance(roi, list) and len(roi) == 4 else None

    def get_template_path(self, name: str) -> Optional[Path]:
        templates = self.profile.get("templates", {})
        rel = templates.get(name)
        return resolve_resource_path(rel) if rel else None

    @property
    def is_settled_in_match(self) -> bool:
        """Return True once in-match metadata is stable so vision polling can throttle down."""
        return False

    @abstractmethod
    def analyze(
        self,
        frame: Optional[np.ndarray],
        meta: GameMetadata,
        device_tag: str = "",
    ) -> PresenceOutput:
        """Inspect optional screen frame and return Rich Presence output."""

    def reset(self) -> None:
        """Reset per-session state when the user exits the game."""
