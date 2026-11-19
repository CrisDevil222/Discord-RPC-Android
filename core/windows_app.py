"""Windows desktop app integration: single-instance mutex, low CPU priority, startup, and install/uninstall."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

from core.version import APP_ID, APP_NAME, APP_PUBLISHER, APP_VERSION, EXE_ASSET_NAME


_BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
_NORMAL_PRIORITY_CLASS = 0x00000020
_ERROR_ALREADY_EXISTS = 183
_RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_UNINSTALL_REG_PATH = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}"


def set_process_low_priority(enabled: bool = True) -> bool:
    """Lower Windows process priority so background OCR never lags foreground games/apps."""
    if sys.platform != "win32":
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetCurrentProcess()
        priority = _BELOW_NORMAL_PRIORITY_CLASS if enabled else _NORMAL_PRIORITY_CLASS
        return bool(kernel32.SetPriorityClass(handle, priority))
    except Exception:
        return False


class SingleInstanceGuard:
    """Prevent launching duplicate GUI instances on Windows via a named Mutex."""

    def __init__(self, name: str = f"Local\\{APP_ID}_SingleInstance") -> None:
        self.name = name
        self._handle: Optional[int] = None

    def acquire(self) -> bool:
        if sys.platform != "win32":
            return True
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.CreateMutexW(None, False, self.name)
            if not handle:
                return True
            last_err = kernel32.GetLastError()
            if last_err == _ERROR_ALREADY_EXISTS:
                kernel32.CloseHandle(handle)
                return False
            self._handle = int(handle)
            return True
        except Exception:
            return True

    def release(self) -> None:
        if sys.platform == "win32" and self._handle:
            try:
                ctypes.windll.kernel32.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None


def get_install_dir() -> Path:
    """Per-user Windows installation folder (%LOCALAPPDATA%\\Programs\\DiscordRPCAndroid)."""
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        return Path(local_app) / "Programs" / APP_ID
    return Path.home() / "AppData" / "Local" / "Programs" / APP_ID


def get_installed_exe_path() -> Path:
    return get_install_dir() / EXE_ASSET_NAME


def get_start_menu_shortcut_path() -> Path:
    appdata = os.environ.get("APPDATA", "")
    base = Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")
    return base / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{APP_NAME}.lnk"


def get_desktop_shortcut_path() -> Path:
    return Path.home() / "Desktop" / f"{APP_NAME}.lnk"


def is_installed_in_windows() -> bool:
    return get_installed_exe_path().is_file()


def get_current_launch_command(minimized: bool = False, exe_path: Optional[Path] = None) -> str:
    """Build the command string used for Windows Startup registry entry."""
    extra = " --minimized" if minimized else ""
    if exe_path is not None:
        return f'"{exe_path}"{extra}'
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"{extra}'
    project_main = Path(__file__).resolve().parent.parent / "main.py"
    python_exe = Path(sys.executable).resolve()
    pythonw = python_exe.with_name("pythonw.exe")
    launcher = pythonw if pythonw.is_file() else python_exe
    return f'"{launcher}" "{project_main}"{extra}'


def is_startup_enabled() -> bool:
    """Check whether Discord RPC Android is registered in HKCU Run."""
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, APP_ID)
            return bool(val)
    except OSError:
        return False


def set_startup_enabled(
    enabled: bool,
    minimized: bool = True,
    exe_path: Optional[Path] = None,
) -> tuple[bool, str]:
    """Enable or disable automatic launch with Windows (per-user HKCU Run key)."""
    if sys.platform != "win32":
        return False, "Chỉ hỗ trợ trên Windows."
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                cmd = get_current_launch_command(minimized=minimized, exe_path=exe_path)
                winreg.SetValueEx(key, APP_ID, 0, winreg.REG_SZ, cmd)
                return True, "Đã bật khởi động cùng Windows."
            try:
                winreg.DeleteValue(key, APP_ID)
            except FileNotFoundError:
                pass
            return True, "Đã tắt khởi động cùng Windows."
    except OSError as exc:
        return False, f"Không chỉnh được Registry Startup: {exc}"


def create_windows_shortcut(
    target_path: Path,
    shortcut_path: Path,
    *,
    arguments: str = "",
    icon_path: Optional[Path] = None,
    working_dir: Optional[Path] = None,
    description: str = APP_NAME,
) -> bool:
    """Create a Windows .lnk shortcut silently via WScript.Shell without extra packages."""
    if sys.platform != "win32":
        return False
    shortcut_path.parent.mkdir(parents=True, exist_ok=True)
    work = str(working_dir or target_path.parent)
    icon = str(icon_path) if icon_path and icon_path.exists() else f"{target_path},0"

    def _ps_escape(val: str) -> str:
        return val.replace("'", "''")

    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{_ps_escape(str(shortcut_path))}'); "
        f"$s.TargetPath = '{_ps_escape(str(target_path))}'; "
        f"$s.Arguments = '{_ps_escape(arguments)}'; "
        f"$s.WorkingDirectory = '{_ps_escape(work)}'; "
        f"$s.IconLocation = '{_ps_escape(icon)}'; "
        f"$s.Description = '{_ps_escape(description)}'; "
        "$s.Save()"
    )
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10.0,
            check=False,
            creationflags=creationflags,
        )
        return res.returncode == 0 and shortcut_path.is_file()
    except Exception:
        return False


def _register_uninstall_entry(install_dir: Path, exe_path: Path, icon_path: Optional[Path] = None) -> None:
    if sys.platform != "win32":
        return
    try:
        import winreg

        size_kb = int(exe_path.stat().st_size // 1024) if exe_path.is_file() else 102400
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _UNINSTALL_REG_PATH) as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
            winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
            winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, APP_PUBLISHER)
            winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
            winreg.SetValueEx(
                key,
                "DisplayIcon",
                0,
                winreg.REG_SZ,
                str(icon_path) if icon_path and icon_path.is_file() else str(exe_path),
            )
            winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, f'"{exe_path}" --uninstall')
            winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, size_kb)
            winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
    except OSError:
        pass


def install_to_windows(
    *,
    source_exe: Optional[Path] = None,
    create_desktop_shortcut: bool = True,
    enable_startup: Optional[bool] = None,
    start_minimized: bool = True,
) -> tuple[bool, str, Optional[Path]]:
    """Install Discord RPC Android into %LOCALAPPDATA%\\Programs with Start Menu, Desktop & Apps entry."""
    if sys.platform != "win32":
        return False, "Chỉ hỗ trợ cài đặt trên Windows.", None

    from core.app_icon import ensure_ico_file
    from core.config import BASE_DIR

    install_dir = get_install_dir()
    install_dir.mkdir(parents=True, exist_ok=True)
    target_exe = get_installed_exe_path()

    if source_exe is None:
        if getattr(sys, "frozen", False):
            source_exe = Path(sys.executable).resolve()
        else:
            dist_candidate = BASE_DIR / "dist" / EXE_ASSET_NAME
            if dist_candidate.is_file():
                source_exe = dist_candidate

    if source_exe is None or not source_exe.is_file():
        return False, "Chưa có file Discord-RPC-Android.exe để cài đặt (hãy build .exe trước).", None

    try:
        if source_exe.resolve() != target_exe.resolve():
            shutil.copy2(source_exe, target_exe)
    except OSError as exc:
        return False, f"Không sao chép được file cài đặt vào {install_dir}: {exc}", None

    # Carry over user config.json / games.json if migrating from portable location
    for fname in ("config.json", "games.json"):
        src_cfg = BASE_DIR / fname
        dst_cfg = install_dir / fname
        if src_cfg.is_file() and not dst_cfg.exists():
            try:
                shutil.copy2(src_cfg, dst_cfg)
            except OSError:
                pass

    ico_path = ensure_ico_file(install_dir / "app_icon.ico")

    create_windows_shortcut(
        target_exe,
        get_start_menu_shortcut_path(),
        icon_path=ico_path,
        working_dir=install_dir,
    )
    if create_desktop_shortcut:
        create_windows_shortcut(
            target_exe,
            get_desktop_shortcut_path(),
            icon_path=ico_path,
            working_dir=install_dir,
        )

    _register_uninstall_entry(install_dir, target_exe, ico_path)

    if enable_startup is True or (enable_startup is None and is_startup_enabled()):
        set_startup_enabled(True, minimized=start_minimized, exe_path=target_exe)

    return True, f"Đã cài đặt thành công vào {install_dir} (Start Menu & Desktop).", target_exe


def uninstall_from_windows() -> tuple[bool, str]:
    """Remove Start Menu/Desktop shortcuts, Startup entry, and Installed Apps registration."""
    if sys.platform != "win32":
        return False, "Chỉ hỗ trợ trên Windows."

    set_startup_enabled(False)

    for lnk in (get_start_menu_shortcut_path(), get_desktop_shortcut_path()):
        try:
            if lnk.exists():
                lnk.unlink()
        except OSError:
            pass

    try:
        import winreg

        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, _UNINSTALL_REG_PATH)
    except OSError:
        pass

    install_dir = get_install_dir()
    current_exe = Path(sys.executable).resolve() if getattr(sys, "frozen", False) else None
    running_from_install = bool(current_exe and install_dir in current_exe.parents)

    if install_dir.is_dir() and not running_from_install:
        try:
            shutil.rmtree(install_dir, ignore_errors=True)
        except OSError:
            pass
    elif install_dir.is_dir() and running_from_install:
        # Defer removal after current process exits
        ps = (
            f"Start-Sleep -Seconds 2; "
            f"Remove-Item -LiteralPath '{str(install_dir).replace(chr(39), chr(39)*2)}' -Recurse -Force -ErrorAction SilentlyContinue"
        )
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            subprocess.Popen(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
        except OSError:
            pass

    return True, "Đã gỡ lối tắt, mục khởi động và đăng ký ứng dụng khỏi Windows."


def open_folder_in_explorer(path: Path) -> None:
    """Open a folder in Windows Explorer safely."""
    try:
        target = path if path.is_dir() else path.parent
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
    except OSError:
        pass
