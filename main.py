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
        print("[-] Không tìm thấy thiết bị Android nào qua USB hoặc Wi-Fi ADB.")
        return 1

    print(f"[+] Đang kết nối: {serial} ({adb.device_model or 'Android'})")
    detected = adb.get_installed_game_packages()
    registry_pkgs = set(resolver.registry.all_packages().keys())
    all_pkgs = sorted(detected | registry_pkgs)

    if not all_pkgs:
        print("[-] Không tìm thấy game nào.")
        return 0

    print(f"\n{'Package':<36} | {'Tên hiển thị':<28} | {'Detector':<12} | {'Nguồn'}")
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
    """Ensure Vietnamese UTF-8 output works cleanly on Windows consoles and frozen .exe."""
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
            input("\nNhấn Enter để thoát...")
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
    parser = argparse.ArgumentParser(description="Discord Rich Presence cho game Android qua ADB + Vision")
    parser.add_argument("--config", type=Path, default=None, help="Đường dẫn file config.json")
    parser.add_argument("--cli", action="store_true", help="Chạy chế độ dòng lệnh (không mở giao diện)")
    parser.add_argument("--minimized", action="store_true", help="Khởi chạy thu gọn xuống khay hệ thống")
    parser.add_argument("--list-games", action="store_true", help="Liệt kê các game đang detect được trên điện thoại")
    parser.add_argument("--once", action="store_true", help="Chạy 1 chu kỳ kiểm tra rồi thoát")
    parser.add_argument("--scrcpy", action="store_true", help="Tự mở scrcpy nếu chưa mở và đọc khung hình từ scrcpy")
    parser.add_argument("--install", action="store_true", help="Cài ứng dụng vào Windows (Start Menu & Desktop)")
    parser.add_argument("--uninstall", action="store_true", help="Gỡ lối tắt và đăng ký ứng dụng khỏi Windows")
    parser.add_argument("--check-update", action="store_true", help="Kiểm tra phiên bản mới trên GitHub Releases")
    parser.add_argument("--version", action="store_true", help="Hiển thị phiên bản ứng dụng")
    parser.add_argument(
        "--capture-source",
        choices=["auto", "scrcpy", "adb"],
        default=None,
        help="Chọn nguồn lấy ảnh màn hình (auto ưu tiên cửa sổ scrcpy nếu đang mở)",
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
            print(f"[+] Có phiên bản mới: v{info.latest_version} (hiện tại: v{info.current_version})")
            print(f"    Link: {info.release_url}")
        else:
            print(f"[+] Bạn đang dùng phiên bản mới nhất (v{info.current_version}).")
        return 0

    from core.windows_app import SingleInstanceGuard, set_process_low_priority

    set_process_low_priority(config.performance.low_priority_process)

    cli_mode = args.cli or args.list_games or args.once or args.scrcpy or (args.capture_source is not None)
    if not cli_mode:
        guard = SingleInstanceGuard()
        if not guard.acquire():
            _show_windows_message(
                APP_NAME,
                "Ứng dụng đang chạy ngầm ở khay hệ thống (góc phải thanh Taskbar).\n"
                "Nhấp đúp biểu tượng Discord RPC Android ở khay hệ thống để mở lại cửa sổ.",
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
        print("[!] Bạn chưa điền Discord Application Client ID!")
        print(f"    Hãy mở {BASE_DIR / 'config.json'} và sửa 'client_id', hoặc đặt biến môi trường DISCORD_CLIENT_ID.")
        if not args.once:
            _pause_if_frozen()
        return 1

    print(f"[*] Đang khởi động {APP_NAME} v{APP_VERSION}...")
    print(
        f"[*] ADB: {adb.adb_path} (mode={config.connection_mode}) | "
        f"Hiệu năng: {config.performance.preset} ({config.performance.ocr_threads} luồng OCR)"
    )
    print(
        f"[*] Vision OCR: {'BẬT' if config.vision.enabled else 'TẮT'} "
        f"(nguồn: {grabber.mode}) | Auto-detect game mới: {'BẬT' if config.auto_detect_games else 'TẮT'}"
    )

    if controller.presence.connect():
        print("[+] Đã kết nối Discord Desktop IPC!")
    else:
        print("[!] Chưa kết nối được Discord Desktop (sẽ tự kết nối lại khi bạn mở Discord).")

    try:
        while True:
            controller.tick()
            if args.once:
                break
            time.sleep(controller.recommended_sleep_sec)
    except KeyboardInterrupt:
        print("\n[*] Đang dừng Discord RPC...")
    except Exception as exc:
        print(f"\n[!] Lỗi khi chạy: {exc}")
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
