"""Configuration and hot-reloadable game registry."""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.i18n import normalize_language


if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
else:
    BASE_DIR = Path(__file__).resolve().parent.parent
    RESOURCE_DIR = BASE_DIR


def resolve_resource_path(relative_path: str | Path) -> Path:
    """Resolve data file preferring user overrides in BASE_DIR over bundled RESOURCE_DIR."""
    rel = Path(relative_path)
    user_candidate = BASE_DIR / rel
    if user_candidate.exists():
        return user_candidate
    bundled = RESOURCE_DIR / rel
    if bundled.exists():
        return bundled
    return user_candidate


def ensure_user_config_exists(config_path: Path | None = None) -> Path:
    """Create config.json next to executable/project from config.example.json on first run."""
    target = config_path or (BASE_DIR / "config.json")
    if not target.exists():
        example = resolve_resource_path("config.example.json")
        if example.exists():
            shutil.copy2(example, target)
    return target


DEFAULT_CLIENT_ID = "1454094403076358187"
CONFIG_SCHEMA_VERSION = 2

PERFORMANCE_PRESETS: dict[str, dict[str, Any]] = {
    "eco": {
        "label": "Eco CPU (Ultra Light)",
        "check_interval_sec": 2.5,
        "vision_interval_sec": 4.0,
        "in_match_vision_interval_sec": 8.0,
        "idle_check_interval_sec": 5.0,
        "ocr_threads": 1,
        "scrcpy_max_size": 800,
        "scrcpy_max_fps": 1,
        "scrcpy_bitrate": "1M",
        "low_priority_process": True,
    },
    "balanced": {
        "label": "Balanced (Recommended)",
        "check_interval_sec": 2.0,
        "vision_interval_sec": 2.5,
        "in_match_vision_interval_sec": 6.0,
        "idle_check_interval_sec": 4.0,
        "ocr_threads": 2,
        "scrcpy_max_size": 960,
        "scrcpy_max_fps": 1,
        "scrcpy_bitrate": "1M",
        "low_priority_process": True,
    },
    "fast": {
        "label": "Fast (High Responsiveness)",
        "check_interval_sec": 1.5,
        "vision_interval_sec": 1.5,
        "in_match_vision_interval_sec": 3.5,
        "idle_check_interval_sec": 3.0,
        "ocr_threads": 3,
        "scrcpy_max_size": 1024,
        "scrcpy_max_fps": 2,
        "scrcpy_bitrate": "2M",
        "low_priority_process": True,
    },
}


@dataclass
class ScrcpyConfig:
    """Settings for capturing frames from a live or hidden background scrcpy window."""

    mode: str = "auto"
    path: str = ""
    window_title: str = ""
    auto_launch: bool = True
    hidden: bool = True
    max_size: int = 960
    max_fps: int = 1
    bitrate: str = "1M"


@dataclass
class VisionConfig:
    """Settings controlling screen capture and OCR/template detection."""

    enabled: bool = True
    interval_sec: float = 2.5
    ocr_lang: str = "vi"
    save_debug_crops: bool = False
    scrcpy: ScrcpyConfig = field(default_factory=ScrcpyConfig)


@dataclass
class PerformanceConfig:
    """CPU/memory optimization settings to keep the app lag-free in the background."""

    preset: str = "balanced"
    ocr_threads: int = 2
    in_match_vision_interval_sec: float = 6.0
    idle_check_interval_sec: float = 4.0
    low_priority_process: bool = True


@dataclass
class UpdateConfig:
    """Auto-update settings for GitHub Releases."""

    check_on_startup: bool = True
    github_token: str = ""


@dataclass
class DisplayConfig:
    """Settings controlling Discord Rich Presence presentation."""

    status_display_type: str = "details"
    show_device_info: bool = False
    show_battery: bool = False
    reset_timer_on_match: bool = False
    fallback_image: str = "default"


@dataclass
class AppConfig:
    """Top-level runtime configuration."""

    language: str = "en"
    client_id: str = DEFAULT_CLIENT_ID
    adb_path: str = ""
    connection_mode: str = "auto"
    phone_ip: str = ""
    phone_port: int = 5555
    check_interval_sec: float = 2.0
    grace_period_sec: float = 45.0
    auto_detect_games: bool = True
    auto_start_rpc: bool = True
    start_with_windows: bool = False
    start_minimized: bool = False
    play_store_country: str = "vn"
    play_store_lang: str = "vi"
    vision: VisionConfig = field(default_factory=VisionConfig)
    performance: PerformanceConfig = field(default_factory=PerformanceConfig)
    updates: UpdateConfig = field(default_factory=UpdateConfig)
    display: DisplayConfig = field(default_factory=DisplayConfig)
    ignore_packages: list[str] = field(default_factory=list)
    home_packages: list[str] = field(default_factory=list)

    @property
    def is_client_id_configured(self) -> bool:
        return bool(self.client_id) and self.client_id != "YOUR-CLIENT-ID"


def apply_performance_preset(config: AppConfig, preset_name: str) -> AppConfig:
    """Apply one of the predefined CPU performance presets onto an AppConfig in-place."""
    key = preset_name.strip().lower()
    preset = PERFORMANCE_PRESETS.get(key)
    if not preset:
        return config
    config.performance.preset = key
    config.performance.ocr_threads = int(preset["ocr_threads"])
    config.performance.in_match_vision_interval_sec = float(preset["in_match_vision_interval_sec"])
    config.performance.idle_check_interval_sec = float(preset["idle_check_interval_sec"])
    config.performance.low_priority_process = bool(preset["low_priority_process"])
    config.check_interval_sec = float(preset["check_interval_sec"])
    config.vision.interval_sec = float(preset["vision_interval_sec"])
    config.vision.scrcpy.max_size = int(preset["scrcpy_max_size"])
    config.vision.scrcpy.max_fps = int(preset["scrcpy_max_fps"])
    config.vision.scrcpy.bitrate = str(preset["scrcpy_bitrate"])
    return config


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    return data if isinstance(data, dict) else {}


def load_config(config_path: Path | None = None) -> AppConfig:
    """Load runtime configuration from JSON file and environment variables."""
    target = config_path or (BASE_DIR / "config.json")
    if not target.exists():
        example = resolve_resource_path("config.example.json")
        raw = _load_json(example)
    else:
        raw = _load_json(target)

    vision_raw = raw.get("vision", {}) or {}
    scrcpy_raw = vision_raw.get("scrcpy", {}) or {}
    perf_raw = raw.get("performance", {}) or {}
    upd_raw = raw.get("updates", {}) or {}
    display_raw = raw.get("display", {}) or {}

    raw_client_id = str(raw.get("client_id", "")).strip()
    if not raw_client_id or raw_client_id == "YOUR-CLIENT-ID":
        raw_client_id = DEFAULT_CLIENT_ID
    client_id = os.environ.get("DISCORD_CLIENT_ID") or raw_client_id

    preset = str(perf_raw.get("preset", "balanced")).strip().lower()
    if preset not in PERFORMANCE_PRESETS:
        preset = "balanced"
    ocr_threads = max(1, min(4, int(perf_raw.get("ocr_threads", 2))))

    config_version = int(raw.get("config_version", 1) or 1)
    # Migrate v1 configs (which inherited show_device_info/show_battery=True defaults) to clean display
    if config_version < CONFIG_SCHEMA_VERSION:
        show_device_info = False
        show_battery = False
    else:
        show_device_info = bool(display_raw.get("show_device_info", False))
        show_battery = bool(display_raw.get("show_battery", False))

    return AppConfig(
        language=normalize_language(raw.get("language", "en")),
        client_id=client_id,
        adb_path=str(raw.get("adb_path", "")).strip(),
        connection_mode=str(raw.get("connection_mode", "auto")).strip().lower(),
        phone_ip=str(raw.get("phone_ip", "")).strip(),
        phone_port=int(raw.get("phone_port", 5555)),
        check_interval_sec=float(raw.get("check_interval_sec", 2.0)),
        grace_period_sec=float(raw.get("grace_period_sec", 45.0)),
        auto_detect_games=bool(raw.get("auto_detect_games", True)),
        auto_start_rpc=bool(raw.get("auto_start_rpc", True)),
        start_with_windows=bool(raw.get("start_with_windows", False)),
        start_minimized=bool(raw.get("start_minimized", False)),
        play_store_country=str(raw.get("play_store_country", "vn")).strip(),
        play_store_lang=str(raw.get("play_store_lang", "vi")).strip(),
        vision=VisionConfig(
            enabled=bool(vision_raw.get("enabled", True)),
            interval_sec=float(vision_raw.get("interval_sec", 2.5)),
            ocr_lang=str(vision_raw.get("ocr_lang", "vi")),
            save_debug_crops=bool(vision_raw.get("save_debug_crops", False)),
            scrcpy=ScrcpyConfig(
                mode=str(scrcpy_raw.get("mode", "auto")).strip().lower(),
                path=str(scrcpy_raw.get("path", "")).strip(),
                window_title=str(scrcpy_raw.get("window_title", "")).strip(),
                auto_launch=bool(scrcpy_raw.get("auto_launch", True)),
                hidden=bool(scrcpy_raw.get("hidden", True)),
                max_size=int(scrcpy_raw.get("max_size", 960)),
                max_fps=int(scrcpy_raw.get("max_fps", 1)),
                bitrate=str(scrcpy_raw.get("bitrate", "1M")).strip() or "1M",
            ),
        ),
        performance=PerformanceConfig(
            preset=preset,
            ocr_threads=ocr_threads,
            in_match_vision_interval_sec=float(perf_raw.get("in_match_vision_interval_sec", 6.0)),
            idle_check_interval_sec=float(perf_raw.get("idle_check_interval_sec", 4.0)),
            low_priority_process=bool(perf_raw.get("low_priority_process", True)),
        ),
        updates=UpdateConfig(
            check_on_startup=bool(upd_raw.get("check_on_startup", True)),
            github_token=str(upd_raw.get("github_token", "")).strip(),
        ),
        display=DisplayConfig(
            status_display_type=str(display_raw.get("status_display_type", "details")).lower(),
            show_device_info=show_device_info,
            show_battery=show_battery,
            reset_timer_on_match=bool(display_raw.get("reset_timer_on_match", False)),
            fallback_image=str(display_raw.get("fallback_image", "default")),
        ),
        ignore_packages=[str(p) for p in raw.get("ignore_packages", [])],
        home_packages=[str(p) for p in raw.get("home_packages", [])],
    )


def save_config(config: AppConfig, config_path: Path | None = None) -> Path:
    """Persist runtime configuration back to config.json while preserving existing structure."""
    target = config_path or (BASE_DIR / "config.json")
    existing = _load_json(target) if target.exists() else {}
    if not existing:
        example = resolve_resource_path("config.example.json")
        if example.exists():
            existing = _load_json(example)

    existing["config_version"] = CONFIG_SCHEMA_VERSION
    existing["language"] = normalize_language(config.language)
    existing["client_id"] = config.client_id.strip() or DEFAULT_CLIENT_ID
    existing["adb_path"] = config.adb_path.strip()
    existing["connection_mode"] = config.connection_mode.strip().lower() or "auto"
    existing["phone_ip"] = config.phone_ip.strip()
    existing["phone_port"] = int(config.phone_port)
    existing["check_interval_sec"] = float(config.check_interval_sec)
    existing["grace_period_sec"] = float(config.grace_period_sec)
    existing["auto_detect_games"] = bool(config.auto_detect_games)
    existing["auto_start_rpc"] = bool(config.auto_start_rpc)
    existing["start_with_windows"] = bool(config.start_with_windows)
    existing["start_minimized"] = bool(config.start_minimized)
    existing["play_store_country"] = config.play_store_country
    existing["play_store_lang"] = config.play_store_lang
    existing["vision"] = {
        "enabled": bool(config.vision.enabled),
        "interval_sec": float(config.vision.interval_sec),
        "ocr_lang": config.vision.ocr_lang,
        "save_debug_crops": bool(config.vision.save_debug_crops),
        "scrcpy": {
            "mode": config.vision.scrcpy.mode,
            "path": config.vision.scrcpy.path.strip(),
            "window_title": config.vision.scrcpy.window_title,
            "auto_launch": bool(config.vision.scrcpy.auto_launch),
            "hidden": bool(config.vision.scrcpy.hidden),
            "max_size": int(config.vision.scrcpy.max_size),
            "max_fps": int(config.vision.scrcpy.max_fps),
            "bitrate": config.vision.scrcpy.bitrate.strip() or "1M",
        },
    }
    existing["performance"] = {
        "preset": config.performance.preset,
        "ocr_threads": max(1, min(4, int(config.performance.ocr_threads))),
        "in_match_vision_interval_sec": float(config.performance.in_match_vision_interval_sec),
        "idle_check_interval_sec": float(config.performance.idle_check_interval_sec),
        "low_priority_process": bool(config.performance.low_priority_process),
    }
    existing["updates"] = {
        "check_on_startup": bool(config.updates.check_on_startup),
        "github_token": config.updates.github_token.strip(),
    }
    existing["display"] = {
        "status_display_type": config.display.status_display_type,
        "show_device_info": bool(config.display.show_device_info),
        "show_battery": bool(config.display.show_battery),
        "reset_timer_on_match": bool(config.display.reset_timer_on_match),
        "fallback_image": config.display.fallback_image,
    }
    if config.ignore_packages:
        existing["ignore_packages"] = list(config.ignore_packages)
    if config.home_packages:
        existing["home_packages"] = list(config.home_packages)

    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        json.dump(existing, handle, ensure_ascii=False, indent=2)
    return target


class GameRegistry:
    """Hot-reloadable registry backed by games.json."""

    def __init__(self, games_path: Path | None = None) -> None:
        self._explicit_path = games_path
        self.path = games_path or resolve_resource_path("games.json")
        self._mtime: float = -1.0
        self._games: dict[str, dict[str, Any]] = {}
        self.reload_if_changed()

    def reload_if_changed(self) -> bool:
        """Reload games.json if its modification time changed."""
        if self._explicit_path is None:
            self.path = resolve_resource_path("games.json")
        if not self.path.exists():
            self._games = {}
            self._mtime = -1.0
            return False

        mtime = self.path.stat().st_mtime
        if mtime == self._mtime:
            return False

        self._games = _load_json(self.path)
        self._mtime = mtime
        return True

    def get(self, package_name: str) -> dict[str, Any] | None:
        """Return custom configuration for a package, hot-reloading if needed."""
        self.reload_if_changed()
        entry = self._games.get(package_name)
        return entry if isinstance(entry, dict) else None

    def all_packages(self) -> dict[str, dict[str, Any]]:
        self.reload_if_changed()
        return dict(self._games)
