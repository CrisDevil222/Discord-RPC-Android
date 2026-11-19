"""Main entry point for Discord RPC Android."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from core.config import BASE_DIR, GameRegistry, ensure_user_config_exists, load_config
from core.version import APP_NAME, APP_VERSION


def _build_controller(
    config_path: Path | None = None,
    launch_scrcpy: bool = False,
    capture_source: str | None = None,
):
    from core.adb_client import AdbClient
    from core.metadata_resolver import MetadataResolver
    from core.presence import PresenceManager
    from core.screen_grabber import ScreenGrabber
    from core.session import RpcSessionController
    from core.vision import VisionEngine

    config = load_config(config_path)
    registry = GameRegistry()
    adb = AdbClient(
        adb_path=config.adb_path,
        connection_mode=config.connection_mode,
        phone_ip=config.phone_ip,
        phone_port=config.phone_port,
    )
    resolver = MetadataResolver(
        registry=registry,
        auto_detect_games=config.auto_detect_games,
        country=config.play_store_country,
        lang=config.play_store_lang,
    )
    presence = PresenceManager(
        client_id=config.client_id,
        status_display_type=config.display.status_display_type,
        fallback_image=config.display.fallback_image,
    )
    vision = (
        VisionEngine(
            ocr_lang=config.vision.ocr_lang,
            ocr_threads=config.performance.ocr_threads,
        )
        if config.vision.enabled
        else None
    )
    grabber = ScreenGrabber(
        adb=adb,
        mode=capture_source or config.vision.scrcpy.mode,
        scrcpy_path=config.vision.scrcpy.path,
        window_title=config.vision.scrcpy.window_title,
        auto_launch=launch_scrcpy or config.vision.scrcpy.auto_launch,
        hidden=False if launch_scrcpy else config.vision.scrcpy.hidden,
        max_size=config.vision.scrcpy.max_size,
        max_fps=config.vision.scrcpy.max_fps,
        bitrate=config.vision.scrcpy.bitrate,
        low_priority=config.performance.low_priority_process,
    )
    controller = RpcSessionController(
        config=config,
        adb=adb,
        resolver=resolver,
        presence=presence,
        vision=vision,
        screen_grabber=grabber,
    )
    return controller, adb, resolver, grabber


def _cmd_list_games(adb, resolver) -> int:
    try:
        serial = adb.ensure_connected()
    except PermissionError as exc:
        print(f"[-] {exc}")
        return 1

    if not serial:
        print("[-] No Android device found via USB or Wi-Fi ADB.")
        return 1

    print(f"[+] Connected: {serial} ({adb.device_model or 'Android'})")
    detected = adb.get_installed_game_packages()
    registry_pkgs = set(resolver.registry.all_packages().keys())
    all_pkgs = sorted(detected | registry_pkgs)

    if not all_pkgs:
        print("[-] No games found.")
        return 0

    print(f"\n{'Package':<36} | {'Display Name':<28} | {'Detector':<12} | {'Source'}")
    print("-" * 98)
    for pkg in all_pkgs:
        meta = resolver.resolve(pkg, detected)
        in_device = "device" if pkg in detected else "games.json"
        print(f"{pkg:<36} | {meta.name[:28]:<28} | {meta.detector:<12} | {in_device}")
    return 0


def _attach_parent_console_if_needed() -> None:
    """Attach CLI streams when a --windowed Windows executable is invoked with CLI flags."""
    if sys.platform != "win32":
        return
    if sys.stdout is None or sys.stderr is None:
        try:
            import ctypes

            if ctypes.windll.kernel32.AttachConsole(-1):
                if sys.stdout is None:
                    sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
                if sys.stderr is None:
                    sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        except Exception:
            pass


def _configure_console_utf8() -> None:
    """Ensure UTF-8 output works cleanly on Windows consoles and frozen .exe."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except Exception:
            pass
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _pause_if_frozen() -> None:
    if getattr(sys, "frozen", False) and sys.stdin and sys.stdin.isatty():
        try:
            input("\nPress Enter to exit...")
        except EOFError:
            pass


def _show_windows_message(title: str, message: str) -> None:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, message, title, 0x40)
            return
        except Exception:
            pass
    print(f"{title}: {message}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Discord Rich Presence for Android games via ADB + PUBG Mobile Vision")
    parser.add_argument("--config", type=Path, default=None, help="Path to config.json")
    parser.add_argument("--cli", action="store_true", help="Run in terminal CLI mode (no GUI)")
    parser.add_argument("--minimized", action="store_true", help="Start minimized to the System Tray")
    parser.add_argument("--list-games", action="store_true", help="List games detected on phone and games.json")
    parser.add_argument("--once", action="store_true", help="Run one polling cycle and exit")
    parser.add_argument("--scrcpy", action="store_true", help="Launch visible scrcpy window for frame capture")
    parser.add_argument("--install", action="store_true", help="Install app into Windows (Start Menu & Desktop)")
    parser.add_argument("--uninstall", action="store_true", help="Remove Windows shortcuts and app registration")
    parser.add_argument("--check-update", action="store_true", help="Check GitHub Releases for a newer version")
    parser.add_argument("--version", action="store_true", help="Print application version")
    parser.add_argument(
        "--capture-source",
        choices=["auto", "scrcpy", "adb"],
        default=None,
        help="Frame capture source (auto prefers scrcpy over ADB)",
    )
    args = parser.parse_args(argv)

    if args.version:
        _attach_parent_console_if_needed()
        _configure_console_utf8()
        print(f"{APP_NAME} v{APP_VERSION}")
        return 0

    if args.install:
        from core.windows_app import install_to_windows

        ok, msg, _ = install_to_windows(create_desktop_shortcut=True)
        if getattr(sys, "frozen", False) and not args.cli:
            _show_windows_message(APP_NAME, msg)
        else:
            _attach_parent_console_if_needed()
            _configure_console_utf8()
            print(msg)
        return 0 if ok else 1

    if args.uninstall:
        from core.windows_app import uninstall_from_windows

        ok, msg = uninstall_from_windows()
        if getattr(sys, "frozen", False) and not args.cli:
            _show_windows_message(APP_NAME, msg)
        else:
            _attach_parent_console_if_needed()
            _configure_console_utf8()
            print(msg)
        return 0 if ok else 1

    if args.config is None:
        ensure_user_config_exists()

    config = load_config(args.config)

    if args.check_update:
        _attach_parent_console_if_needed()
        _configure_console_utf8()
        from core.updater import check_for_updates

        info = check_for_updates(github_token=config.updates.github_token)
        if info.error:
            print(f"[!] {info.error}")
            return 1
        if info.is_update_available:
            print(f"[+] Update available: v{info.latest_version} (current: v{info.current_version})")
            print(f"    URL: {info.release_url}")
        else:
            print(f"[+] You are already on the latest version (v{info.current_version}).")
        return 0

    from core.windows_app import SingleInstanceGuard, set_process_low_priority

    set_process_low_priority(config.performance.low_priority_process)

    cli_mode = args.cli or args.list_games or args.once or args.scrcpy or (args.capture_source is not None)
    if not cli_mode:
        guard = SingleInstanceGuard()
        if not guard.acquire():
            _show_windows_message(
                APP_NAME,
                "Discord RPC Android is already running in the System Tray (bottom-right of your taskbar).\n"
                "Double-click its tray icon to reopen the window.",
            )
            return 0
        try:
            from gui import launch_gui

            start_min = args.minimized or config.start_minimized
            return launch_gui(config_path=args.config, start_minimized=start_min)
        finally:
            guard.release()

    _attach_parent_console_if_needed()
    _configure_console_utf8()

    controller, adb, resolver, grabber = _build_controller(
        args.config,
        launch_scrcpy=args.scrcpy,
        capture_source=args.capture_source,
    )

    if args.list_games:
        return _cmd_list_games(adb, resolver)

    if not config.is_client_id_configured:
        print("[!] Discord Application Client ID is not configured!")
        print(f"    Edit 'client_id' in {BASE_DIR / 'config.json'} or set DISCORD_CLIENT_ID.")
        if not args.once:
            _pause_if_frozen()
        return 1

    print(f"[*] Starting {APP_NAME} v{APP_VERSION}...")
    print(
        f"[*] ADB: {adb.adb_path} (mode={config.connection_mode}) | "
        f"Performance: {config.performance.preset} ({config.performance.ocr_threads} OCR threads)"
    )
    print(
        f"[*] PUBG Mobile Vision OCR: {'ON' if config.vision.enabled else 'OFF'} "
        f"(source: {grabber.mode}) | Auto-detect new games: {'ON' if config.auto_detect_games else 'OFF'}"
    )

    if controller.presence.connect():
        print("[+] Connected to Discord Desktop IPC!")
    else:
        print("[!] Waiting for Discord Desktop (will auto-reconnect once opened).")

    try:
        while True:
            controller.tick()
            if args.once:
                break
            time.sleep(controller.recommended_sleep_sec)
    except KeyboardInterrupt:
        print("\n[*] Stopping Discord RPC...")
    except Exception as exc:
        print(f"\n[!] Runtime error: {exc}")
        if not args.once:
            _pause_if_frozen()
        return 1
    finally:
        grabber.close()
        controller.presence.clear()
        controller.presence.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
