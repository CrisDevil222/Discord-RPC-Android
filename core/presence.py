"""Discord Rich Presence IPC manager with auto-reconnect and smart throttling."""

from __future__ import annotations

import time
from typing import Any, Optional

from pypresence import Presence

try:
    from pypresence.types import ActivityType, StatusDisplayType
except ImportError:  # pragma: no cover - fallback for older pypresence
    ActivityType = None
    StatusDisplayType = None


def _resolve_status_display_type(value: str) -> Any:
    if StatusDisplayType is None:
        return None
    mapping = {
        "name": StatusDisplayType.NAME,
        "state": StatusDisplayType.STATE,
        "details": StatusDisplayType.DETAILS,
    }
    return mapping.get(value.lower(), StatusDisplayType.DETAILS)


class PresenceManager:
    """Manages Discord Desktop local IPC connection and presence updates."""

    def __init__(
        self,
        client_id: str,
        status_display_type: str = "details",
        fallback_image: str = "default",
        min_minor_update_interval: float = 15.0,
    ) -> None:
        self.client_id = client_id
        self.status_display_type = _resolve_status_display_type(status_display_type)
        self.fallback_image = fallback_image
        self.min_minor_update_interval = min_minor_update_interval
        self._rpc: Optional[Presence] = None
        self._connected = False
        self._last_payload: Optional[dict[str, Any]] = None
        self._last_update_ts: float = 0.0
        self._is_cleared = True

    def connect(self) -> bool:
        """Connect to the local Discord Desktop client via IPC."""
        try:
            self.close()
            self._rpc = Presence(self.client_id)
            self._rpc.connect()
            self._connected = True
            return True
        except Exception:
            self._connected = False
            self._rpc = None
            return False

    def close(self) -> None:
        """Close the IPC connection cleanly."""
        if self._rpc is not None:
            try:
                self._rpc.close()
            except Exception:
                pass
        self._rpc = None
        self._connected = False

    def _ensure_connected(self) -> bool:
        if self._connected and self._rpc is not None:
            return True
        return self.connect()

    def update(
        self,
        *,
        details: str,
        state: str,
        large_image: str = "",
        large_text: str = "",
        small_image: str = "",
        small_text: str = "",
        large_url: str = "",
        start_time: Optional[float] = None,
        party_id: str = "",
        party_size: Optional[list[int]] = None,
    ) -> bool:
        """Send an update to Discord if payload changed meaningfully."""
        if not self._ensure_connected():
            return False

        payload: dict[str, Any] = {
            "details": details[:128],
            "state": state[:128],
            "large_image": large_image or self.fallback_image,
            "large_text": (large_text or details)[:128],
        }
        if small_image:
            payload["small_image"] = small_image
        if small_text:
            payload["small_text"] = small_text[:128]
        if large_url:
            payload["large_url"] = large_url
        if start_time is not None:
            payload["start"] = int(start_time)
        if party_id and party_size and len(party_size) == 2:
            payload["party_id"] = party_id
            payload["party_size"] = party_size
        if ActivityType is not None:
            payload["activity_type"] = ActivityType.PLAYING
        if self.status_display_type is not None:
            payload["status_display_type"] = self.status_display_type

        now = time.monotonic()
        if not self._is_cleared and self._last_payload == payload:
            return True

        # Check whether only minor metadata (small_text/small_image) changed
        if not self._is_cleared and self._last_payload is not None:
            major_keys = ("details", "state", "large_image", "start", "party_size")
            major_changed = any(self._last_payload.get(k) != payload.get(k) for k in major_keys)
            if not major_changed and (now - self._last_update_ts) < self.min_minor_update_interval:
                return True

        assert self._rpc is not None
        try:
            self._rpc.update(**payload)
            self._last_payload = payload
            self._last_update_ts = now
            self._is_cleared = False
            return True
        except Exception:
            # Retry once after reconnecting IPC (handles Discord Desktop restart)
            if self.connect() and self._rpc is not None:
                try:
                    self._rpc.update(**payload)
                    self._last_payload = payload
                    self._last_update_ts = now
                    self._is_cleared = False
                    return True
                except Exception:
                    pass
            self._connected = False
            return False

    def clear(self) -> None:
        """Clear active Discord Rich Presence."""
        if self._is_cleared:
            return
        if self._rpc is not None and self._connected:
            try:
                self._rpc.clear()
            except Exception:
                self._connected = False
        self._last_payload = None
        self._is_cleared = True
