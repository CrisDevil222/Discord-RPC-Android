"""Game detector factory (deep Vision focused exclusively on PUBG Mobile)."""

from __future__ import annotations

from typing import Optional

from core.metadata_resolver import GameMetadata
from core.vision import VisionEngine
from detectors.base import BaseGameDetector
from detectors.generic import GenericGameDetector
from detectors.pubg_mobile import PubgMobileDetector


def create_detector(meta: GameMetadata, vision: Optional[VisionEngine] = None) -> BaseGameDetector:
    """Instantiate PUBG Mobile deep detector or lightweight generic detector for all other games."""
    key = meta.detector.lower()
    if key == "pubg_mobile":
        return PubgMobileDetector(vision=vision, profile_name=meta.profile or "pubg_mobile")
    return GenericGameDetector(vision=vision, profile_name="")
