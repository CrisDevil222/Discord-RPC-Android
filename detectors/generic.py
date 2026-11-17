"""Fallback detector for any game without a dedicated vision profile."""

from __future__ import annotations

from typing import Optional

import numpy as np

from core.metadata_resolver import GameMetadata
from detectors.base import BaseGameDetector, PresenceOutput


class GenericGameDetector(BaseGameDetector):
    """Generic detector displaying game title, icon, and device status."""

    def analyze(
        self,
        frame: Optional[np.ndarray],
        meta: GameMetadata,
        device_tag: str = "",
    ) -> PresenceOutput:
        state_text = f"Đang chơi • {device_tag}" if device_tag else "Đang chơi trên Android"
        return PresenceOutput(
            details=meta.name,
            state=state_text,
            large_image=meta.icon_url,
            large_text=meta.name,
            small_text=device_tag,
            large_url=meta.store_url,
        )
