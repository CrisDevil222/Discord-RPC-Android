"""Main entry point for Discord RPC Android."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from core.config import BASE_DIR, GameRegistry, ensure_user_config_exists, load_config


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
    vision = VisionEngine(ocr_lang=config.vision.ocr_lang) if config.vision.enabled else None
    grabber = ScreenGrabber(
        adb=adb,
        mode=capture_source or config.vision.scrcpy.mode,
        scrcpy_path=config.vision.scrcpy.path,
        window_title=config.vision.scrcpy.window_title,
        auto_launch=launch_scrcpy or config.vision.scrcpy.auto_launch,
        hidden=False if launch_scrcpy else config.vision.scrcpy.hidden,
        max_size=config.vision.scrcpy.max_size,
        max_fps=config.vision.scrcpy.max_fps,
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Discord Rich Presence cho game Android qua ADB + Vision")
    parser.add_argument("--config", type=Path, default=None, help="Đường dẫn file config.json")
    parser.add_argument("--cli", action="store_true", help="Chạy chế độ dòng lệnh (không mở giao diện)")
    parser.add_argument("--list-games", action="store_true", help="Liệt kê các game đang detect được trên điện thoại")
    parser.add_argument("--once", action="store_true", help="Chạy 1 chu kỳ kiểm tra rồi thoát")
    parser.add_argument("--scrcpy", action="store_true", help="Tự mở scrcpy nếu chưa mở và đọc khung hình từ scrcpy")
    parser.add_argument(
        "--capture-source",
        choices=["auto", "scrcpy", "adb"],
        default=None,
        help="Chọn nguồn lấy ảnh màn hình (auto ưu tiên cửa sổ scrcpy nếu đang mở)",
    )
    args = parser.parse_args(argv)

    if args.config is None:
        ensure_user_config_exists()

    cli_mode = args.cli or args.list_games or args.once or args.scrcpy or (args.capture_source is not None)
    if not cli_mode:
        from gui import launch_gui

        return launch_gui(config_path=args.config)

    _attach_parent_console_if_needed()
    _configure_console_utf8()

    config = load_config(args.config)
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

    print("[*] Đang khởi động Discord RPC Android...")
    print(f"[*] ADB: {adb.adb_path} (mode={config.connection_mode})")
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
            time.sleep(config.check_interval_sec)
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
