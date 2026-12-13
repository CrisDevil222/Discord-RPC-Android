"""Discord Rich Presence IPC manager with auto-reconnect and smart throttling."""

from __future__ import annotations

import asyncio
import json
import os
import struct
import sys
import time
from typing import Any, Optional

from pypresence import Presence
from pypresence.exceptions import DiscordError, DiscordNotFound, InvalidID

try:
    from pypresence.types import ActivityType, StatusDisplayType
except ImportError:  # pragma: no cover - fallback for older pypresence
    ActivityType = None
    StatusDisplayType = None


def _iter_discord_ipc_candidates(pipe: Optional[int] = None) -> list[str]:
    """Discover Discord IPC pipe paths for both classic Electron and Phoenix (Rust) clients.

    Discord Phoenix's Rust NamedPipeServer rejects `os.path.exists()` (`False`) and read-only
    `open(path, 'r')` (`OSError 22`), which causes stock `pypresence.utils.get_ipc_path()` to fail.
    """
    if sys.platform == "win32":
        if pipe is not None:
            return [rf"\\.\pipe\discord-ipc-{pipe}"]
        discovered: list[str] = []
        try:
            for entry in os.scandir(r"\\?\pipe"):
                if entry.name.startswith("discord-ipc-"):
                    discovered.append(rf"\\.\pipe\{entry.name}")
        except OSError:
            pass
        if discovered:
            discovered.sort(
                key=lambda p: int(p.rsplit("-", 1)[-1]) if p.rsplit("-", 1)[-1].isdigit() else 99
            )
            return discovered
        return [rf"\\.\pipe\discord-ipc-{i}" for i in range(10)]

    from pypresence.utils import get_ipc_path

    found = get_ipc_path(pipe)
    return [found] if found else []


class _PhoenixCompatiblePresence(Presence):
    """Presence client with direct duplex pipe handshake for Discord Phoenix (Rust) and Electron."""

    def _close_writer_quietly(self) -> None:
        if self.sock_writer is not None:
            try:
                self.sock_writer.close()
            except Exception:
                pass
        self.sock_writer = None
        self.sock_reader = None

    async def handshake(self) -> None:
        candidates = _iter_discord_ipc_candidates(self.pipe)
        if not candidates:
            raise DiscordNotFound

        last_err: Optional[Exception] = None
        for ipc_path in candidates:
            self._close_writer_quietly()
            try:
                await asyncio.wait_for(self.create_reader_writer(ipc_path), timeout=3.0)
                self.send_data(0, {"v": 1, "client_id": self.client_id})
                assert self.sock_reader is not None
                preamble = await asyncio.wait_for(self.sock_reader.read(8), timeout=4.0)
                if len(preamble) < 8:
                    continue
                _, length = struct.unpack("<ii", preamble[:8])
                raw = await asyncio.wait_for(self.sock_reader.read(length), timeout=4.0)
                data = json.loads(raw.decode("utf-8"))
                if "code" in data:
                    if data.get("message") == "Invalid Client ID":
                        raise InvalidID
                    raise DiscordError(data["code"], data.get("message", "Discord IPC error"))
                if self._events_on:
                    self.sock_reader.feed_data = self.on_event
                return
            except (InvalidID, DiscordError):
                self._close_writer_quietly()
                raise
            except Exception as exc:
                last_err = exc
                self._close_writer_quietly()
                continue

        if last_err is not None:
            raise DiscordNotFound from last_err
        raise DiscordNotFound

    def close(self) -> None:
        try:
            if self.sock_writer is not None:
                try:
                    self.send_data(2, {"v": 1, "client_id": self.client_id})
                except Exception:
                    pass
                try:
                    self.sock_writer.close()
                except Exception:
                    pass
                if sys.platform == "win32":
                    try:
                        self.sock_writer._call_connection_lost(None)
                    except Exception:
                        pass
        finally:
            self.sock_writer = None
            self.sock_reader = None
            try:
                if self.loop is not None and not self.loop.is_closed():
                    self.loop.close()
            except Exception:
                pass


def _resolve_status_display_type(value: str, *, promoted_name: bool = False) -> Any:
    if StatusDisplayType is None:
        return None
    key = value.strip().lower()
    if promoted_name and key == "details":
        return StatusDisplayType.NAME
    mapping = {
        "name": StatusDisplayType.NAME,
        "state": StatusDisplayType.STATE,
        "details": StatusDisplayType.DETAILS,
    }
    return mapping.get(key, StatusDisplayType.NAME if promoted_name else StatusDisplayType.DETAILS)


def _format_rpc_lines(
    *,
    name: str,
    details: str,
    state: str,
    has_party: bool = False,
) -> tuple[str, Optional[str], Optional[str], bool]:
    """Build `(activity_name, rpc_details, rpc_state, promoted_name)` without duplicate title lines."""
    explicit_name = name.strip()
    clean_details = details.strip()
    clean_state = state.strip()

    if explicit_name and explicit_name != clean_details:
        return (
            explicit_name[:128],
            clean_details[:128] if clean_details else None,
            clean_state[:128] if clean_state else None,
            False,
        )

    activity_name = (explicit_name or clean_details or "Android Game")[:128]
    if not clean_state:
        return activity_name, None, None, True

    if " • " in clean_state:
        head, tail = clean_state.split(" • ", 1)
        head = head.strip()
        tail = tail.strip()
        if len(head) >= 2 and len(tail) >= 2:
            return activity_name, head[:128], tail[:128], True

    if has_party:
        return activity_name, None, clean_state[:128], True

    return activity_name, clean_state[:128], None, True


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
        self._status_display_type_key = status_display_type
        self.status_display_type = _resolve_status_display_type(status_display_type)
        self.fallback_image = fallback_image
        self.min_minor_update_interval = min_minor_update_interval
        self._rpc: Optional[Presence] = None
        self._connected = False
        self._last_payload: Optional[dict[str, Any]] = None
        self._last_update_ts: float = 0.0
        self._is_cleared = True

    def connect(self) -> bool:
        """Connect to the local Discord Desktop client (Electron or Rust Phoenix) via IPC."""
        try:
            self.close()
            self._rpc = _PhoenixCompatiblePresence(self.client_id)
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
        name: str = "",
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

        has_party = bool(party_id and party_size and len(party_size) == 2)
        activity_name, rpc_details, rpc_state, promoted_name = _format_rpc_lines(
            name=name,
            details=details,
            state=state,
            has_party=has_party,
        )

        payload: dict[str, Any] = {
            "name": activity_name,
            "large_image": large_image or self.fallback_image,
            "large_text": (large_text or activity_name)[:128],
        }
        if rpc_details:
            payload["details"] = rpc_details
        if rpc_state:
            payload["state"] = rpc_state
        if small_image:
            payload["small_image"] = small_image
        if small_text:
            payload["small_text"] = small_text[:128]
        if large_url:
            payload["large_url"] = large_url
        if start_time is not None:
            payload["start"] = int(start_time)
        if has_party:
            payload["party_id"] = party_id
            payload["party_size"] = party_size
        if ActivityType is not None:
            payload["activity_type"] = ActivityType.PLAYING
        resolved_display_type = _resolve_status_display_type(
            self._status_display_type_key,
            promoted_name=promoted_name,
        )
        if resolved_display_type is not None:
            if (
                StatusDisplayType is not None
                and resolved_display_type == StatusDisplayType.STATE
                and not rpc_state
                and rpc_details
            ):
                resolved_display_type = StatusDisplayType.DETAILS
            payload["status_display_type"] = resolved_display_type

        now = time.monotonic()
        if not self._is_cleared and self._last_payload == payload:
            return True

        # Check whether only minor metadata (small_text/small_image) changed
        if not self._is_cleared and self._last_payload is not None:
            major_keys = ("name", "details", "state", "large_image", "start", "party_size")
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
