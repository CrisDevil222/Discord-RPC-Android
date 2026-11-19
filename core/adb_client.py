"""ADB device discovery, fast batched state polling, and screen capture."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import cv2
import numpy as np


_DEVICE_LINE_RE = re.compile(r"^(\S+)\s+(device|unauthorized|offline|authorizing)\b(.*)$")
_MODEL_RE = re.compile(r"\bmodel:([^\s]+)")
_ACTIVITY_RECORD_RE = re.compile(r"([A-Za-z0-9_$.]+)/([A-Za-z0-9_$.]+)")
_MDNS_RE = re.compile(r"_adb-tls-connect\._tcp\s+([0-9.]+:\d+)")
_BATTERY_LEVEL_RE = re.compile(r"^\s*level:\s*(\d+)\s*$", re.MULTILINE)
_GAME_NO_INTERVENTION_RE = re.compile(r"No intervention found for package\s+([A-Za-z0-9_.]+)")
_GAME_MANAGED_RE = re.compile(r"\[Name:([A-Za-z0-9_.]+)\s+Modes:")


@dataclass
class AdbDevice:
    """Represents a device listed by `adb devices -l`."""

    serial: str
    state: str
    model: str = ""


@dataclass
class DeviceSnapshot:
    """Single-roundtrip state snapshot from the connected Android device."""

    serial: str
    is_screen_on: bool
    foreground_package: Optional[str]
    foreground_activity: Optional[str]
    battery_level: Optional[int]
    device_model: str = ""


def find_adb_executable(configured_path: str = "") -> str:
    """Locate adb.exe from config, PATH, or common Windows Android SDK locations."""
    if configured_path and Path(configured_path).is_file():
        return configured_path

    in_path = shutil.which("adb")
    if in_path:
        return in_path

    local_appdata = os.environ.get("LOCALAPPDATA", "")
    user_profile = os.environ.get("USERPROFILE", "")
    from core.config import BASE_DIR

    candidates = [
        BASE_DIR / "adb.exe",
        BASE_DIR / "platform-tools" / "adb.exe",
        Path(local_appdata) / "Android" / "Sdk" / "platform-tools" / "adb.exe",
        Path(user_profile) / "Downloads" / "platform-tools-latest-windows" / "platform-tools" / "adb.exe",
        Path("C:/platform-tools/adb.exe"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)

    raise FileNotFoundError(
        "adb.exe not found. Please install Android Platform Tools or set 'adb_path' in config.json."
    )


def parse_adb_devices(output: str) -> list[AdbDevice]:
    """Parse `adb devices -l` output into AdbDevice objects."""
    devices: list[AdbDevice] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        match = _DEVICE_LINE_RE.match(line)
        if not match:
            continue
        serial, state, extra = match.groups()
        model_match = _MODEL_RE.search(extra)
        model = model_match.group(1) if model_match else ""
        devices.append(AdbDevice(serial=serial, state=state, model=model))
    return devices


def parse_mdns_services(output: str) -> list[str]:
    """Extract `ip:port` endpoints from `adb mdns services` output."""
    return _MDNS_RE.findall(output)


def parse_foreground_activity(activities_output: str, window_output: str = "") -> tuple[Optional[str], Optional[str]]:
    """Extract `(package_name, activity_name)` prioritizing ActivityManager over WindowManager.

    Android 14-17+ OEM ROMs (like Vivo OriginOS) reliably expose `topResumedActivity`
    and `ResumedActivity` in `dumpsys activity activities`, while `dumpsys window windows`
    may omit `mCurrentFocus` or report system overlays.
    """
    preferred_markers = ("topResumedActivity", "ResumedActivity", "mResumedActivity")
    for marker in preferred_markers:
        for line in activities_output.splitlines():
            if marker in line and "/" in line:
                match = _ACTIVITY_RECORD_RE.search(line)
                if match:
                    return match.group(1), match.group(2)

    for marker in ("mCurrentFocus", "mFocusedApp"):
        for line in window_output.splitlines():
            if marker in line and "/" in line and "Window{null" not in line:
                match = _ACTIVITY_RECORD_RE.search(line)
                if match:
                    return match.group(1), match.group(2)

    return None, None


def parse_screen_awake(power_output: str) -> bool:
    """Determine whether the screen is interactive/awake from `dumpsys power` output."""
    if not power_output.strip():
        return True

    if "mWakefulness=Asleep" in power_output or "mWakefulness=Dozing" in power_output:
        return False
    if "Display Power: state=OFF" in power_output or "Display Power: state=DOZE" in power_output:
        return False
    if "mHoldingDisplaySuspendBlocker=false" in power_output and "mWakefulness=Awake" not in power_output:
        return False
    return True


def parse_battery_level(battery_output: str) -> Optional[int]:
    """Extract battery percentage from `dumpsys battery`."""
    match = _BATTERY_LEVEL_RE.search(battery_output)
    return int(match.group(1)) if match else None


def parse_dumpsys_game(game_output: str) -> set[str]:
    """Extract installed game package names reported by Android `GameManagerService`."""
    games: set[str] = set()
    games.update(_GAME_NO_INTERVENTION_RE.findall(game_output))
    games.update(_GAME_MANAGED_RE.findall(game_output))
    return games


class AdbClient:
    """Resilient ADB client supporting USB, static Wi-Fi TCP/IP, and mDNS Wireless Debugging."""

    def __init__(
        self,
        adb_path: str = "",
        connection_mode: str = "auto",
        phone_ip: str = "",
        phone_port: int = 5555,
    ) -> None:
        self.adb_path = find_adb_executable(adb_path)
        self.connection_mode = connection_mode
        self.phone_ip = phone_ip
        self.phone_port = phone_port
        self.active_serial: Optional[str] = None
        self.device_model: str = ""

    def _run(self, args: list[str], timeout: float = 8.0) -> subprocess.CompletedProcess[bytes]:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        try:
            return subprocess.run(
                [self.adb_path, *args],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                check=False,
                creationflags=creationflags,
            )
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(
                args=[self.adb_path, *args],
                returncode=124,
                stdout=b"",
                stderr=b"ADB command timed out",
            )

    def _connect_endpoint(self, endpoint: str) -> bool:
        res = self._run(["connect", endpoint], timeout=5.0)
        if res.returncode != 0:
            return False
        text = res.stdout.decode("utf-8", errors="ignore").lower()
        return ("connected to" in text or "already connected" in text) and "cannot" not in text and "failed" not in text

    def ensure_connected(self) -> Optional[str]:
        """Ensure a usable ADB device serial is attached and authorized."""
        res = self._run(["devices", "-l"], timeout=10.0)
        if res.returncode != 0:
            self.active_serial = None
            return None
        devices = parse_adb_devices(res.stdout.decode("utf-8", errors="ignore"))

        ready = [d for d in devices if d.state == "device"]
        if ready:
            if self.connection_mode == "usb":
                candidates = [d for d in ready if ":" not in d.serial]
            elif self.connection_mode == "wifi":
                candidates = [d for d in ready if ":" in d.serial]
            else:
                usb = [d for d in ready if ":" not in d.serial]
                candidates = usb if usb else ready

            if candidates:
                chosen = candidates[0]
                self.active_serial = chosen.serial
                if chosen.model:
                    self.device_model = chosen.model.replace("_", " ")
                return self.active_serial

        unauthorized = [d for d in devices if d.state in ("unauthorized", "authorizing")]
        if unauthorized:
            self.active_serial = None
            raise PermissionError(
                f"Device {unauthorized[0].serial} is unauthorized. Please accept the USB Debugging prompt on your phone."
            )

        if self.connection_mode == "usb":
            self.active_serial = None
            return None

        # Try Android 11+ Wireless Debugging mDNS auto-discovery first
        mdns_res = self._run(["mdns", "services"], timeout=3.0)
        for endpoint in parse_mdns_services(mdns_res.stdout.decode("utf-8", errors="ignore")):
            if self._connect_endpoint(endpoint):
                self.active_serial = endpoint
                self._refresh_device_model()
                return endpoint

        # Fall back to configured static IP:port
        if self.phone_ip and self.phone_ip != "YOUR-PHONE-IP":
            endpoint = f"{self.phone_ip}:{self.phone_port}"
            if self._connect_endpoint(endpoint):
                self.active_serial = endpoint
                self._refresh_device_model()
                return endpoint

        self.active_serial = None
        return None

    def _refresh_device_model(self) -> None:
        if self.device_model or not self.active_serial:
            return
        res = self._run(["-s", self.active_serial, "shell", "getprop ro.product.model"], timeout=3.0)
        if res.returncode == 0:
            model = res.stdout.decode("utf-8", errors="ignore").strip()
            if model:
                self.device_model = model

    def get_device_snapshot(self) -> Optional[DeviceSnapshot]:
        """Collect screen state, foreground app, and battery in one ADB shell roundtrip."""
        serial = self.active_serial or self.ensure_connected()
        if not serial:
            return None

        shell_cmd = (
            "echo '===PWR==='; "
            "dumpsys power | grep -E 'mWakefulness=|Display Power:|mHoldingDisplaySuspendBlocker='; "
            "echo '===ACT==='; "
            "dumpsys activity activities | grep -E 'topResumedActivity|ResumedActivity|mResumedActivity'; "
            "echo '===BAT==='; "
            "dumpsys battery | grep 'level:'; "
            "echo '===END==='"
        )
        res = self._run(["-s", serial, "shell", shell_cmd], timeout=6.0)
        if res.returncode != 0:
            self.active_serial = None
            return None

        text = res.stdout.decode("utf-8", errors="ignore")
        sections = self._split_sections(text)
        is_screen_on = parse_screen_awake(sections.get("PWR", ""))
        pkg, act = parse_foreground_activity(sections.get("ACT", ""))

        # Only invoke dumpsys window as fallback if ActivityManager returned nothing
        if pkg is None and is_screen_on:
            win_res = self._run(
                ["-s", serial, "shell", "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'"],
                timeout=5.0,
            )
            win_text = win_res.stdout.decode("utf-8", errors="ignore")
            pkg, act = parse_foreground_activity("", win_text)

        battery = parse_battery_level(sections.get("BAT", ""))
        return DeviceSnapshot(
            serial=serial,
            is_screen_on=is_screen_on,
            foreground_package=pkg,
            foreground_activity=act,
            battery_level=battery,
            device_model=self.device_model,
        )

    def get_installed_game_packages(self) -> set[str]:
        """Query Android GameManagerService (`dumpsys game`) for installed games."""
        serial = self.active_serial or self.ensure_connected()
        if not serial:
            return set()
        res = self._run(["-s", serial, "shell", "dumpsys game"], timeout=6.0)
        if res.returncode != 0:
            return set()
        return parse_dumpsys_game(res.stdout.decode("utf-8", errors="ignore"))

    def capture_screen_bgr(self) -> Optional[np.ndarray]:
        """Capture current device screen directly into an OpenCV BGR image."""
        serial = self.active_serial or self.ensure_connected()
        if not serial:
            return None
        res = self._run(["-s", serial, "exec-out", "screencap", "-p"], timeout=8.0)
        if res.returncode != 0 or not res.stdout:
            return None
        buf = np.frombuffer(res.stdout, dtype=np.uint8)
        image = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        return image

    @staticmethod
    def _split_sections(text: str) -> dict[str, str]:
        sections: dict[str, list[str]] = {}
        current = "DEFAULT"
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("===") and stripped.endswith("===") and len(stripped) > 6:
                current = stripped.strip("=")
                sections.setdefault(current, [])
            else:
                sections.setdefault(current, []).append(line)
        return {k: "\n".join(v) for k, v in sections.items()}
