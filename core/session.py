"""Session state machine coordinating ADB polling, grace period, detectors, and Discord RPC."""

from __future__ import annotations

import time
from typing import Any, Callable, Optional

from core.adb_client import AdbClient, DeviceSnapshot
from core.config import AppConfig, GameRegistry
from core.metadata_resolver import GameMetadata, MetadataResolver
from core.presence import PresenceManager
from core.screen_grabber import ScreenGrabber
from core.vision import (
    VisionEngine,
    compute_frame_signature,
    frames_changed,
    normalize_frame_for_vision,
)
from detectors import create_detector
from detectors.base import BaseGameDetector
from detectors.generic import GenericGameDetector


class RpcSessionController:
    """Coordinates foreground detection, grace-period handling, vision updates, and Discord RPC."""

    def __init__(
        self,
        config: AppConfig,
        adb: AdbClient,
        resolver: MetadataResolver,
        presence: PresenceManager,
        vision: Optional[VisionEngine] = None,
        screen_grabber: Optional[ScreenGrabber] = None,
        logger: Callable[[str], None] = print,
        on_state_update: Optional[Callable[[dict[str, Any]], None]] = None,
    ) -> None:
        self.config = config
        self.adb = adb
        self.resolver = resolver
        self.presence = presence
        self.vision = vision
        self.screen_grabber = screen_grabber
        self.log = logger
        self.on_state_update = on_state_update

        self.active_package: Optional[str] = None
        self.active_meta: Optional[GameMetadata] = None
        self.active_detector: Optional[BaseGameDetector] = None
        self.session_start_ts: Optional[float] = None
        self.away_since_ts: Optional[float] = None
        self.last_vision_ts: float = 0.0
        self.last_ocr_ts: float = 0.0
        self.last_frame_sig = None
        self.last_logged_pkg: str = ""
        self.last_logged_state: str = ""
        self.known_games: set[str] = set()
        self.last_games_refresh_ts: float = 0.0
        self._last_device_active: bool = False

    @property
    def recommended_sleep_sec(self) -> float:
        """Return slower idle polling delay when phone is disconnected or screen is OFF."""
        if not self._last_device_active:
            return max(self.config.check_interval_sec, self.config.performance.idle_check_interval_sec)
        return self.config.check_interval_sec

    def refresh_known_games(self, now: Optional[float] = None, force: bool = False) -> None:
        ts = now if now is not None else time.time()
        if not force and (ts - self.last_games_refresh_ts) < 60.0:
            return
        games = self.adb.get_installed_game_packages()
        if games:
            self.known_games = games
        self.last_games_refresh_ts = ts

    def _clear_session(self, reason: str) -> None:
        if self.active_package is not None:
            self.log(f"[RPC] Cleared presence ({reason}).")
        if self.active_detector is not None:
            self.active_detector.reset()
        if self.screen_grabber is not None:
            self.screen_grabber.stop_managed()
        self.presence.clear()
        self.active_package = None
        self.active_meta = None
        self.active_detector = None
        self.session_start_ts = None
        self.away_since_ts = None
        self.last_frame_sig = None
        self.last_ocr_ts = 0.0
        self.last_logged_state = ""

    def _format_device_tag(self, snapshot: DeviceSnapshot) -> str:
        parts: list[str] = []
        if self.config.display.show_device_info and snapshot.device_model:
            parts.append(snapshot.device_model)
        if self.config.display.show_battery and snapshot.battery_level is not None:
            parts.append(f"{snapshot.battery_level}%")
        return " • ".join(parts)

    def _handle_away(self, now: float, reason: str) -> None:
        if self.active_package is None:
            return
        if self.away_since_ts is None:
            self.away_since_ts = now
            return
        if (now - self.away_since_ts) >= min(6.0, self.config.grace_period_sec):
            if self.screen_grabber is not None:
                self.screen_grabber.stop_managed()
        if (now - self.away_since_ts) >= self.config.grace_period_sec:
            self._clear_session(reason)

    def _emit_state(
        self,
        *,
        snapshot: Optional[DeviceSnapshot] = None,
        details: str = "",
        state: str = "",
        icon_url: str = "",
        error: str = "",
    ) -> None:
        if self.on_state_update is None:
            return
        serial = snapshot.serial if snapshot is not None else (self.adb.active_serial or "")
        connection_kind = "Wi-Fi" if (serial and ":" in serial) else ("USB" if serial else "")
        active_meta = self.active_meta
        payload = {
            "adb_connected": snapshot is not None,
            "serial": serial,
            "connection_kind": connection_kind,
            "device_model": (snapshot.device_model if snapshot else self.adb.device_model) or "",
            "battery": snapshot.battery_level if snapshot else None,
            "screen_on": snapshot.is_screen_on if snapshot else False,
            "foreground_package": (snapshot.foreground_package if snapshot else "") or "",
            "active_package": self.active_package or "",
            "active_game": active_meta.name if active_meta else "",
            "detector": active_meta.detector if active_meta else "",
            "icon_url": icon_url or (active_meta.icon_url if active_meta else ""),
            "details": details or (active_meta.name if active_meta else ""),
            "state": state or self.last_logged_state,
            "session_start_ts": self.session_start_ts,
            "away_since_ts": self.away_since_ts,
            "discord_connected": bool(getattr(self.presence, "_connected", False)),
            "capture_source": (getattr(self.screen_grabber, "_last_source", "") if self.screen_grabber else "adb") or "",
            "perf_preset": self.config.performance.preset,
            "settled_in_match": bool(self.active_detector and self.active_detector.is_settled_in_match),
            "error": error,
        }
        try:
            self.on_state_update(payload)
        except Exception:
            pass

    def tick(self, now: Optional[float] = None) -> None:
        """Execute one polling cycle."""
        ts = now if now is not None else time.time()

        try:
            snapshot = self.adb.get_device_snapshot()
        except PermissionError as exc:
            self.log(f"[!] {exc}")
            self._handle_away(ts, "ADB unauthorized")
            self._emit_state(error=str(exc))
            return

        if snapshot is None:
            self._last_device_active = False
            self._handle_away(ts, "ADB disconnected")
            self._emit_state()
            return

        if not snapshot.is_screen_on or not snapshot.foreground_package:
            self._last_device_active = False
            self._handle_away(ts, "screen off")
            self._emit_state(snapshot=snapshot)
            return

        self._last_device_active = True

        pkg = snapshot.foreground_package
        if pkg != self.last_logged_pkg:
            self.log(f"[System] Foreground app: {pkg}")
            self.last_logged_pkg = pkg

        if pkg in self.config.ignore_packages:
            self._emit_state(snapshot=snapshot)
            return

        self.refresh_known_games(now=ts)
        meta = self.resolver.resolve(pkg, self.known_games)

        if not meta.is_game:
            self._handle_away(ts, f"switched to {pkg}")
            self._emit_state(snapshot=snapshot)
            return

        # Back in game (or continuing game)
        self.away_since_ts = None

        if pkg != self.active_package:
            if self.active_detector is not None:
                self.active_detector.reset()
            self.active_package = pkg
            self.active_meta = meta
            self.active_detector = create_detector(meta, vision=self.vision, language=self.config.language)
            if isinstance(self.active_detector, GenericGameDetector) and self.screen_grabber is not None:
                self.screen_grabber.stop_managed()
            self.session_start_ts = ts
            self.last_vision_ts = 0.0
            self.last_ocr_ts = 0.0
            self.last_frame_sig = None
            self.last_logged_state = ""
            mode_tag = "pubg_mobile" if not isinstance(self.active_detector, GenericGameDetector) else "generic"
            self.log(f"[+] Game detected: {meta.name} (detector={mode_tag})")

        assert self.active_detector is not None
        frame = None
        effective_vision_interval = (
            max(self.config.vision.interval_sec, self.config.performance.in_match_vision_interval_sec)
            if self.active_detector.is_settled_in_match
            else self.config.vision.interval_sec
        )
        should_run_vision = (
            self.config.vision.enabled
            and not isinstance(self.active_detector, GenericGameDetector)
            and (ts - self.last_vision_ts) >= effective_vision_interval
        )
        if should_run_vision:
            raw_frame = (
                self.screen_grabber.capture()
                if self.screen_grabber is not None
                else self.adb.capture_screen_bgr()
            )
            self.last_vision_ts = ts
            target_width = min(1024, max(800, self.config.vision.scrcpy.max_size))
            normalized_frame = normalize_frame_for_vision(raw_frame, max_width=target_width)
            sig = compute_frame_signature(normalized_frame)
            rescan_interval = 20.0 if self.active_detector.is_settled_in_match else 12.0
            if normalized_frame is not None and (
                self.last_frame_sig is None
                or frames_changed(self.last_frame_sig, sig)
                or (ts - self.last_ocr_ts) >= rescan_interval
            ):
                frame = normalized_frame
                self.last_frame_sig = sig
                self.last_ocr_ts = ts

        device_tag = self._format_device_tag(snapshot)
        out = self.active_detector.analyze(frame, meta, device_tag=device_tag)

        if out.reset_timer and self.config.display.reset_timer_on_match:
            self.session_start_ts = ts

        if out.state != self.last_logged_state:
            self.log(f"[RPC] {out.details} | {out.state}")
            self.last_logged_state = out.state

        self.presence.update(
            details=out.details,
            state=out.state,
            large_image=out.large_image,
            large_text=out.large_text,
            small_image=out.small_image,
            small_text=out.small_text,
            large_url=out.large_url,
            start_time=self.session_start_ts,
            party_id=out.party_id,
            party_size=out.party_size,
        )
        self._emit_state(
            snapshot=snapshot,
            details=out.details,
            state=out.state,
            icon_url=out.large_image or meta.icon_url,
        )
