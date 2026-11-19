"""Screen frame capture supporting live Windows scrcpy window capture with ADB fallback."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from core.adb_client import AdbClient


_PW_RENDERFULLCONTENT = 0x00000002
_PW_CLIENTONLY = 0x00000001
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


def find_scrcpy_executable(configured_path: str = "") -> Optional[str]:
    """Locate scrcpy.exe from config, app folder, PATH, or user Downloads directory."""
    if configured_path and Path(configured_path).is_file():
        return configured_path

    from core.config import BASE_DIR

    for local_candidate in (BASE_DIR / "scrcpy.exe", BASE_DIR / "scrcpy" / "scrcpy.exe"):
        if local_candidate.is_file():
            return str(local_candidate)

    in_path = shutil.which("scrcpy")
    if in_path:
        return in_path

    user_profile = os.environ.get("USERPROFILE", "")
    downloads = Path(user_profile) / "Downloads"
    if downloads.is_dir():
        for exe in sorted(downloads.glob("scrcpy-*/**/scrcpy.exe"), reverse=True):
            if exe.is_file():
                return str(exe)
        direct = downloads / "scrcpy.exe"
        if direct.is_file():
            return str(direct)

    return None


def trim_black_letterbox(frame: np.ndarray, threshold: float = 3.0) -> np.ndarray:
    """Remove solid black SDL letterbox bars quickly using strided sampling."""
    if frame is None or frame.size == 0:
        return frame

    h, w = frame.shape[:2]
    if h < 50 or w < 50:
        return frame

    step = 4 if (h >= 200 and w >= 200) else 1
    sampled = frame[::step, ::step]
    if sampled.ndim == 3:
        # Fast uint16 channel sum (avoids allocating full-size float64 array)
        luma = sampled[:, :, 0].astype(np.uint16) + sampled[:, :, 1] + sampled[:, :, 2]
        thresh_sum = threshold * 3.0
    else:
        luma = sampled
        thresh_sum = threshold

    row_active = np.where(luma.mean(axis=1) > thresh_sum)[0]
    col_active = np.where(luma.mean(axis=0) > thresh_sum)[0]
    if row_active.size == 0 or col_active.size == 0:
        return frame

    y1 = max(0, int(row_active[0]) * step)
    y2 = min(h, (int(row_active[-1]) + 1) * step)
    x1 = max(0, int(col_active[0]) * step)
    x2 = min(w, (int(col_active[-1]) + 1) * step)
    if (y2 - y1) < 50 or (x2 - x1) < 50:
        return frame
    return frame[y1:y2, x1:x2]


def _get_process_image_name(pid: int) -> str:
    if sys.platform != "win32":
        return ""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wt.DWORD(512)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(handle)


_IGNORED_WINDOW_CLASSES = {
    "consolewindowclass",
    "cascadia_hosting_window_class",
    "pseudoconsolewindow",
}


def is_valid_scrcpy_window_candidate(class_name: str, title: str, exe_path: str) -> bool:
    """Filter out console/terminal windows so only the scrcpy SDL video window is captured."""
    cls_low = class_name.strip().lower()
    if cls_low in _IGNORED_WINDOW_CLASSES:
        return False

    title_low = title.strip().lower()
    if any(bad in title_low for bad in (".exe", "powershell", "cmd", "terminal")):
        return False

    exe_low = exe_path.strip().lower()
    return cls_low == "sdl_app" or exe_low.endswith("scrcpy.exe")


def find_scrcpy_window_hwnd(
    title_hint: str = "",
    device_model: str = "",
    exclude_title: str = "",
) -> Optional[int]:
    """Find a visible, non-minimized scrcpy SDL video window handle on Windows."""
    if sys.platform != "win32":
        return None

    user32 = ctypes.windll.user32
    candidates: list[tuple[int, int, int]] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def _enum_cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        if exclude_title and title == exclude_title:
            return True

        cls_buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls_buf, 128)
        class_name = cls_buf.value

        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = _get_process_image_name(pid.value).lower()

        if not is_valid_scrcpy_window_candidate(class_name, title, exe):
            return True

        rect = wt.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(rect))
        area = max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top)
        if area < 200 * 200:
            return True

        is_sdl = class_name.strip().lower() == "sdl_app"
        is_scrcpy_proc = exe.endswith("scrcpy.exe")
        matches_hint = bool(title_hint and title_hint.lower() in title.lower())
        matches_model = bool(device_model and device_model.lower() in title.lower())
        if matches_hint or (not title_hint and (is_scrcpy_proc or matches_model)):
            priority = (
                (4 if is_sdl else 0)
                + (3 if is_scrcpy_proc else 0)
                + (2 if matches_hint else 0)
                + (1 if matches_model else 0)
            )
            candidates.append((priority, area, int(hwnd)))
        return True

    user32.EnumWindows(_enum_cb, 0)
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return candidates[0][2]


def capture_window_bgr(hwnd: int) -> Optional[np.ndarray]:
    """Capture a Windows HWND client area into an OpenCV BGR array."""
    if sys.platform != "win32" or not hwnd:
        return None

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    if not user32.IsWindow(hwnd) or user32.IsIconic(hwnd):
        return None

    rect = wt.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return None
    w, h = rect.right - rect.left, rect.bottom - rect.top
    if w < 100 or h < 100:
        return None

    hwnd_dc = user32.GetWindowDC(hwnd)
    if not hwnd_dc:
        return None
    mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, w, h)
    old_obj = gdi32.SelectObject(mem_dc, bmp)
    try:
        ok = user32.PrintWindow(hwnd, mem_dc, _PW_CLIENTONLY | _PW_RENDERFULLCONTENT)
        if not ok:
            ok = user32.PrintWindow(hwnd, mem_dc, _PW_RENDERFULLCONTENT)
        if not ok:
            return None

        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h
        bmi.biPlanes = 1
        bmi.biBitCount = 32

        buf = ctypes.create_string_buffer(w * h * 4)
        copied = gdi32.GetDIBits(mem_dc, bmp, 0, h, buf, ctypes.byref(bmi), 0)
        if copied == 0:
            return None

        arr = np.frombuffer(buf, dtype=np.uint8).reshape((h, w, 4))[:, :, :3].copy()
        if float(arr.mean()) < 1.5:
            return None
        return trim_black_letterbox(arr)
    finally:
        gdi32.SelectObject(mem_dc, old_obj)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)


_HIDDEN_WINDOW_TITLE = "_DiscordRPC_ScreenGrab"


def _get_offscreen_position() -> tuple[int, int]:
    """Return Windows coordinates outside all active displays for silent background capture."""
    if sys.platform != "win32":
        return -3200, -3200
    user32 = ctypes.windll.user32
    vx = int(user32.GetSystemMetrics(76)) + int(user32.GetSystemMetrics(78)) + 200
    vy = int(user32.GetSystemMetrics(77))
    return vx, vy


def _apply_hidden_toolwindow_style(hwnd: int, vx: int, vy: int) -> None:
    """Remove taskbar / Alt+Tab presence and prevent focus stealing on Windows."""
    if sys.platform != "win32" or not hwnd:
        return
    user32 = ctypes.windll.user32
    ex_style = user32.GetWindowLongW(hwnd, -20)
    new_style = (ex_style & ~0x00040000) | 0x00000080 | 0x08000000  # TOOLWINDOW | NOACTIVATE
    if new_style != ex_style:
        user32.SetWindowLongW(hwnd, -20, new_style)
    user32.SetWindowPos(hwnd, 1, vx, vy, 0, 0, 0x0001 | 0x0010 | 0x0020)


def _is_hwnd_alive_and_visible(hwnd: Optional[int]) -> bool:
    if sys.platform != "win32" or not hwnd:
        return False
    user32 = ctypes.windll.user32
    return bool(user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd))


class ScreenGrabber:
    """Fetches frames from a live or background scrcpy window, falling back to ADB screencap."""

    def __init__(
        self,
        adb: AdbClient,
        mode: str = "auto",
        scrcpy_path: str = "",
        window_title: str = "",
        auto_launch: bool = False,
        hidden: bool = False,
        max_size: int = 960,
        max_fps: int = 1,
        bitrate: str = "1M",
        low_priority: bool = True,
        logger: Callable[[str], None] = print,
    ) -> None:
        self.adb = adb
        self.mode = mode.lower().strip()
        self.scrcpy_path = find_scrcpy_executable(scrcpy_path)
        self.window_title = window_title
        self.auto_launch = auto_launch
        self.hidden = hidden
        self.max_size = max(480, int(max_size))
        self.max_fps = max(1, int(max_fps))
        self.bitrate = (bitrate or "1M").strip()
        self.low_priority = bool(low_priority)
        self.log = logger
        self._last_source: str = ""
        self._scrcpy_proc: Optional[subprocess.Popen[bytes]] = None
        self._proc_is_hidden: bool = False
        self._styled_hwnds: set[int] = set()
        self._offscreen_pos: tuple[int, int] = (-3200, -3200)
        self._cached_user_hwnd: Optional[int] = None
        self._cached_hidden_hwnd: Optional[int] = None
        self._last_user_scan_ts: float = 0.0

    def _find_user_scrcpy_hwnd(self) -> Optional[int]:
        if _is_hwnd_alive_and_visible(self._cached_user_hwnd):
            return self._cached_user_hwnd
        self._cached_user_hwnd = None
        now = time.monotonic()
        # Avoid scanning every Win32 window on every tick when hidden scrcpy is already active
        if self._cached_hidden_hwnd and (now - self._last_user_scan_ts) < 10.0:
            return None
        self._last_user_scan_ts = now
        self._cached_user_hwnd = find_scrcpy_window_hwnd(
            self.window_title,
            self.adb.device_model,
            exclude_title=_HIDDEN_WINDOW_TITLE,
        )
        return self._cached_user_hwnd

    def _find_hidden_scrcpy_hwnd(self) -> Optional[int]:
        if _is_hwnd_alive_and_visible(self._cached_hidden_hwnd):
            return self._cached_hidden_hwnd
        self._cached_hidden_hwnd = find_scrcpy_window_hwnd(_HIDDEN_WINDOW_TITLE)
        return self._cached_hidden_hwnd

    def ensure_scrcpy_running(self) -> bool:
        """Launch scrcpy if auto_launch is enabled and no scrcpy window is active."""
        if self.mode == "adb":
            return False
        if self._find_user_scrcpy_hwnd():
            return True
        if self.hidden and self._find_hidden_scrcpy_hwnd():
            return True
        if not self.auto_launch or not self.scrcpy_path:
            return False
        if self._scrcpy_proc is not None and self._scrcpy_proc.poll() is None:
            return True

        serial = self.adb.active_serial
        if not serial:
            return False

        cmd = [self.scrcpy_path, "-s", serial, "--no-audio"]
        startupinfo = None
        if self.hidden:
            vx, vy = _get_offscreen_position()
            self._offscreen_pos = (vx, vy)
            cmd.extend(
                [
                    "--no-control",
                    f"--max-size={self.max_size}",
                    f"--max-fps={self.max_fps}",
                    f"--video-bit-rate={self.bitrate}",
                    "--window-borderless",
                    f"--window-x={vx}",
                    f"--window-y={vy}",
                    f"--window-title={_HIDDEN_WINDOW_TITLE}",
                ]
            )
            if sys.platform == "win32":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = 4  # SW_SHOWNOACTIVATE

        creationflags = 0
        if sys.platform == "win32":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if self.low_priority:
                creationflags |= _BELOW_NORMAL_PRIORITY_CLASS
        try:
            self._scrcpy_proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                startupinfo=startupinfo,
                creationflags=creationflags,
            )
            self._proc_is_hidden = self.hidden
            kind = f"ngầm {self.max_fps}fps" if self.hidden else ""
            suffix = f" ({kind})" if kind else ""
            self.log(f"[Vision] Đã bật scrcpy{suffix} cho thiết bị {serial}")
            return True
        except OSError as exc:
            self.log(f"[!] Không mở được scrcpy: {exc}")
            return False

    def capture(self) -> Optional[np.ndarray]:
        """Capture current phone screen from user/background scrcpy window or ADB."""
        if self.mode in ("auto", "scrcpy"):
            hwnd = self._find_user_scrcpy_hwnd()
            if hwnd:
                frame = capture_window_bgr(hwnd)
                if frame is not None:
                    self._announce_source("scrcpy")
                    return frame
                self._cached_user_hwnd = None

            if self.auto_launch:
                self.ensure_scrcpy_running()
            if self.hidden:
                hidden_hwnd = self._find_hidden_scrcpy_hwnd()
                if hidden_hwnd:
                    if hidden_hwnd not in self._styled_hwnds:
                        _apply_hidden_toolwindow_style(hidden_hwnd, *self._offscreen_pos)
                        self._styled_hwnds.add(hidden_hwnd)
                    frame = capture_window_bgr(hidden_hwnd)
                    if frame is not None and float(frame[::8, ::8].std()) > 4.0:
                        self._announce_source("scrcpy (ngầm)")
                        return frame

        if self.mode == "scrcpy":
            # Graceful fallback to ADB if scrcpy window is minimized or unavailable
            frame = self.adb.capture_screen_bgr()
            if frame is not None:
                self._announce_source("adb (scrcpy đang khởi động/chưa mở)")
            return frame

        frame = self.adb.capture_screen_bgr()
        if frame is not None:
            self._announce_source("adb")
        return frame

    def _announce_source(self, source: str) -> None:
        if source != self._last_source:
            self.log(f"[Vision] Nguồn khung hình: {source}")
            self._last_source = source

    def stop_managed(self) -> None:
        """Stop background-managed scrcpy when exiting a game or when screen sleeps."""
        if self._proc_is_hidden and self._scrcpy_proc is not None:
            if self._scrcpy_proc.poll() is None:
                self._scrcpy_proc.terminate()
                self.log("[Vision] Đã tạm dừng scrcpy ngầm để tiết kiệm pin & CPU.")
            self._scrcpy_proc = None
            self._proc_is_hidden = False
            self._styled_hwnds.clear()
            self._cached_hidden_hwnd = None
            if self._last_source == "scrcpy (ngầm)":
                self._last_source = ""

    def close(self) -> None:
        if self._scrcpy_proc is not None and self._scrcpy_proc.poll() is None:
            self._scrcpy_proc.terminate()
        self._scrcpy_proc = None
        self._proc_is_hidden = False
        self._styled_hwnds.clear()
        self._cached_user_hwnd = None
        self._cached_hidden_hwnd = None
