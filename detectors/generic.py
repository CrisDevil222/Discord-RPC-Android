"""Lightweight detector for all non-PUBG Mobile games (displays simple Playing status)."""

from __future__ import annotations

from typing import Optional

import numpy as np

from core.metadata_resolver import GameMetadata
from detectors.base import BaseGameDetector, PresenceOutput


class GenericGameDetector(BaseGameDetector):
    """Generic detector displaying game title, icon, and simple Playing state."""

    def analyze(
        self,
        frame: Optional[np.ndarray],
        meta: GameMetadata,
        device_tag: str = "",
    ) -> PresenceOutput:
        state_text = f"Playing • {device_tag}" if device_tag else "Playing"
        return PresenceOutput(
            details=meta.name,
            state=state_text,
            large_image=meta.icon_url,
            large_text=meta.name,
            small_text=device_tag,
            large_url=meta.store_url,
        )
