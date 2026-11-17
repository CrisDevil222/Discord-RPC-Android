"""Game detector factory."""

from __future__ import annotations

from typing import Optional

from core.metadata_resolver import GameMetadata
from core.vision import VisionEngine
from detectors.base import BaseGameDetector
from detectors.codm import CodmDetector
from detectors.generic import GenericGameDetector
from detectors.moba import MobaDetector
from detectors.pubg_mobile import PubgMobileDetector


def create_detector(meta: GameMetadata, vision: Optional[VisionEngine] = None) -> BaseGameDetector:
    """Instantiate the appropriate detector for a resolved game."""
    key = meta.detector.lower()
    if key == "pubg_mobile":
        return PubgMobileDetector(vision=vision, profile_name=meta.profile or "pubg_mobile")
    if key == "moba":
        return MobaDetector(vision=vision, profile_name=meta.profile or "lien_quan")
    if key == "codm":
        return CodmDetector(vision=vision, profile_name=meta.profile or "codm")
    return GenericGameDetector(vision=vision, profile_name=meta.profile)
