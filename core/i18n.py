"""Bilingual (English / Vietnamese) localization for GUI and Discord Rich Presence."""

from __future__ import annotations

from typing import Any


SUPPORTED_LANGUAGES = ("en", "vi")

LANGUAGE_LABELS: dict[str, str] = {
    "en": "English",
    "vi": "Tiếng Việt",
}

_LABEL_TO_LANGUAGE: dict[str, str] = {
    "english": "en",
    "en": "en",
    "tiếng việt": "vi",
    "tieng viet": "vi",
    "vietnamese": "vi",
    "vi": "vi",
    "vn": "vi",
}


def normalize_language(value: Any) -> str:
    """Normalize language code or UI label into 'en' or 'vi' (defaults to 'en')."""
    if not value:
        return "en"
    key = str(value).strip().lower()
    return _LABEL_TO_LANGUAGE.get(key, "en")


def language_to_label(lang: str) -> str:
    return LANGUAGE_LABELS.get(normalize_language(lang), "English")


_PRESET_LABELS: dict[str, dict[str, str]] = {
    "en": {
        "eco": "Eco CPU",
        "balanced": "Balanced",
        "fast": "Fast",
    },
    "vi": {
        "eco": "Siêu nhẹ CPU",
        "balanced": "Cân bằng",
        "fast": "Nhanh",
    },
}


def preset_labels_for_language(lang: str) -> list[str]:
    table = _PRESET_LABELS[normalize_language(lang)]
    return [table["eco"], table["balanced"], table["fast"]]


def preset_key_to_label(key: str, lang: str = "en") -> str:
    table = _PRESET_LABELS[normalize_language(lang)]
    return table.get(key.strip().lower(), table["balanced"])


def preset_label_to_key(label: str) -> str:
    low = (label or "").strip().lower()
    for table in _PRESET_LABELS.values():
        for k, v in table.items():
            if v.lower() == low:
                return k
    if low in ("eco", "balanced", "fast"):
        return low
    return "balanced"


# ------------------------------------------------------ Discord Rich Presence
_PUBG_SCENES: dict[str, dict[str, str]] = {
    "en": {
        "LAUNCHING": "Launching Game",
        "LOBBY": "In Lobby",
        "MODE_SELECT": "Selecting Map",
        "MATCHMAKING": "Matchmaking",
        "LOADING_MATCH": "Loading Match",
        "LOADING": "Loading Match",
        "IN_MATCH": "In Match",
        "MATCH_RESULTS": "Match Results",
        "RETURNING_LOBBY": "Returning to Lobby",
    },
    "vi": {
        "LAUNCHING": "Đang vào game",
        "LOBBY": "Ở sảnh",
        "MODE_SELECT": "Đang chọn map",
        "MATCHMAKING": "Đang tìm trận",
        "LOADING_MATCH": "Đang load vào trận",
        "LOADING": "Đang load vào trận",
        "IN_MATCH": "Trong trận",
        "MATCH_RESULTS": "Tổng kết trận",
        "RETURNING_LOBBY": "Đang load ra sảnh",
    },
}

_PUBG_PLAY_MODES_VI: dict[str, str] = {
    "Classic": "Cổ Điển",
    "Ultimate Royale": "Royale Tối Thượng",
    "Arena": "Đấu Trường",
    "Metro Royale": "Metro Royale",
    "World of Wonder": "World of Wonder",
    "Path of Glory": "Con Đường Vinh Quang",
    "Payload": "Hỏa Lực",
    "Arcade": "Giải Trí",
    "Training": "Sân Tập",
}

_PUBG_MAPS_VI: dict[str, str] = {
    "Arena (TDM)": "Đấu Trường (TDM)",
    "Training Grounds": "Khu Huấn Luyện",
}

_PUBG_EVENTS_VI: dict[str, str] = {
    "Arctic Chronicles": "Sử Thi Băng Giá",
    "Aftermath": "Hậu Tận Thế",
}

_PUBG_RANKED_VI: dict[str, str] = {
    "Ranked": "Xếp Hạng",
    "Unranked": "Không Xếp Hạng",
}


def translate_playing_state(lang: str = "en", device_tag: str = "") -> str:
    base = "Đang chơi" if normalize_language(lang) == "vi" else "Playing"
    return f"{base} • {device_tag}" if device_tag else base


def translate_pubg_scene(scene: str, lang: str = "en") -> str:
    return _PUBG_SCENES[normalize_language(lang)].get(scene, "")


def translate_pubg_play_mode(play_mode: str, lang: str = "en") -> str:
    if normalize_language(lang) == "vi":
        return _PUBG_PLAY_MODES_VI.get(play_mode, play_mode)
    return play_mode


def translate_pubg_map(map_name: str, lang: str = "en") -> str:
    if normalize_language(lang) == "vi":
        return _PUBG_MAPS_VI.get(map_name, map_name)
    return map_name


def translate_pubg_event(event_name: str, lang: str = "en") -> str:
    if normalize_language(lang) == "vi":
        return _PUBG_EVENTS_VI.get(event_name, event_name)
    return event_name


def translate_pubg_event_fallback(lang: str = "en") -> str:
    return "Sự kiện" if normalize_language(lang) == "vi" else "Event"


def translate_pubg_ranked(ranked_label: str, lang: str = "en") -> str:
    if normalize_language(lang) == "vi":
        return _PUBG_RANKED_VI.get(ranked_label, ranked_label)
    return ranked_label


def translate_pubg_team_fallback(lang: str = "en") -> str:
    return "Đội" if normalize_language(lang) == "vi" else "Team"


# --------------------------------------------------------------- Desktop GUI
_UI_STRINGS: dict[str, dict[str, str]] = {
    "en": {
        # Navigation
        "nav_overview": "Overview",
        "nav_games": "Games",
        "nav_settings": "Settings",
        "nav_updates": "Updates & App",
        "nav_logs": "Logs",
        "lang_label": "LANGUAGE",
        # Sidebar status & actions
        "sb_phone_disconnected": "● Phone: Disconnected",
        "sb_phone_connected": "● {model} ({kind})",
        "sb_waiting_adb": "Waiting for USB or Wi-Fi ADB",
        "sb_enable_adb": "Enable USB / Wireless Debugging",
        "sb_battery_serial": "Battery {battery}% • {serial}",
        "sb_discord_waiting": "● Discord: Waiting",
        "sb_discord_connected": "● Discord: Connected",
        "btn_start_rpc": "Start RPC",
        "btn_stop_rpc": "Stop RPC",
        "btn_open_scrcpy": "Open scrcpy",
        "btn_hide_tray": "Hide to Tray",
        # Overview
        "ov_title": "Live Status",
        "badge_stopped": "  STOPPED  ",
        "badge_running": "  RUNNING  ",
        "btn_view_update": "View & Update",
        "rpc_preview_header": "DISCORD RICH PRESENCE PREVIEW",
        "rpc_waiting_title": "Waiting for a game on your Android phone...",
        "rpc_waiting_state": "Deep match/map/squad Vision for PUBG Mobile • Simple 'Playing' status for all other games",
        "rpc_elapsed": "●  {elapsed} elapsed",
        "rpc_device_prefix": "Device: {text}",
        "rpc_device_disconnected": "Device: not connected",
        "metric_adb_title": "ADB CONNECTION",
        "metric_adb_disconnected": "Disconnected",
        "metric_adb_waiting": "Waiting for device...",
        "metric_adb_connected": "{kind} • Connected",
        "metric_perf_title": "PERFORMANCE & OCR",
        "metric_perf_default_sub": "{threads} threads • Low priority",
        "metric_perf_ocr_off": "OCR Off",
        "metric_perf_src": "Source: {src}{settled}",
        "metric_perf_settled": " • Match locked",
        "metric_app_title": "ACTIVE APP",
        "metric_app_none": "None",
        "metric_app_not_detected": "Not detected",
        "metric_app_not_in_game": "Not in game",
        "metric_app_unknown": "Unknown",
        "quick_vision": "PUBG Vision OCR",
        "quick_hidden_scrcpy": "Hidden scrcpy",
        "quick_reset_timer": "Reset match timer",
        "quick_cpu": "CPU:",
        "recent_activity": "RECENT ACTIVITY",
        # Games tab
        "games_title": "Detected & Supported Games",
        "btn_rescan": "Rescan Device",
        "games_search_ph": "Search by game name or package (e.g., pubg, garena, codm...)",
        "games_empty": "No games found yet (connect your Android phone and click Rescan Device).",
        "badge_pubg_vision": " PUBG VISION ",
        "badge_playing_only": " PLAYING ONLY ",
        "src_on_device": "On Device",
        # Settings tab
        "settings_title": "Settings (config.json)",
        "sec_perf": "Performance & CPU Optimization",
        "lbl_cpu_preset": "CPU Preset",
        "lbl_ocr_threads": "OCR CPU Threads (lower = less lag)",
        "lbl_low_priority": "Run at Below-Normal priority (keeps PC smooth)",
        "lbl_in_match_interval": "Settled in-match OCR interval (seconds)",
        "lbl_idle_interval": "Idle / screen-off ADB interval (seconds)",
        "sec_app": "Application, Language & Windows Startup",
        "lbl_language": "Display Language (App & Discord RPC)",
        "lbl_start_windows": "Launch automatically with Windows",
        "lbl_start_minimized": "Start minimized to System Tray",
        "lbl_check_updates": "Auto-check for updates on launch",
        "lbl_auto_start": "Auto-start RPC when app opens",
        "sec_adb": "Android Connection (ADB / Wi-Fi)",
        "lbl_conn_mode": "Connection Mode",
        "lbl_phone_ip": "Fallback Phone IP",
        "lbl_phone_port": "Wi-Fi ADB Port",
        "lbl_adb_path": "adb.exe Path",
        "lbl_check_interval": "Active ADB polling interval (seconds)",
        "lbl_grace_sec": "App-switch grace period (seconds)",
        "lbl_auto_detect": "Auto-detect new games via Play Store",
        "sec_vision": "PUBG Mobile Vision OCR & scrcpy",
        "lbl_vis_enabled": "Enable PUBG Mobile deep Vision OCR",
        "lbl_vis_interval": "Lobby / transition OCR interval (seconds)",
        "lbl_capture_source": "Frame Capture Source",
        "lbl_scrcpy_auto": "Auto-launch scrcpy when PUBG Mobile opens",
        "lbl_scrcpy_hidden": "Run scrcpy hidden off-screen (no window)",
        "lbl_scrcpy_fps": "Hidden scrcpy FPS (1 FPS uses lowest CPU)",
        "lbl_scrcpy_size": "Hidden scrcpy Resolution",
        "lbl_scrcpy_path": "scrcpy.exe Path",
        "sec_display": "Discord Rich Presence Display",
        "lbl_client_id": "Discord Client ID",
        "lbl_display_type": "Discord Status Display Line",
        "lbl_show_dev": "Show device model in Discord status",
        "lbl_show_bat": "Show battery percentage in Discord status",
        "lbl_reset_match": "Reset elapsed timer when a new match starts",
        "btn_browse": "Browse...",
        "btn_reset_defaults": "Reset Defaults",
        "btn_save_apply": "Save & Apply",
        "toast_defaults_loaded": "Defaults loaded (click Save & Apply to persist)",
        "toast_saved": "✓ Saved {filename}",
        "toast_invalid_num": "Invalid numeric value: {err}",
        # Updates & App tab
        "upd_title": "Updates & Windows App",
        "sec_auto_update": "Auto-Update (GitHub Releases)",
        "upd_current_repo": "Current version: v{version} • Repository: {repo}",
        "btn_check_updates": "Check for Updates",
        "btn_download_install": "Download & Install Update",
        "btn_open_releases": "Open Releases Page",
        "upd_notes_placeholder": "Click 'Check for Updates' to view the latest release notes from GitHub.",
        "lbl_github_token": "GitHub Token (optional, for private repo if gh CLI is not signed in):",
        "btn_save_token": "Save Token",
        "toast_token_saved": "✓ Saved GitHub Token to config.json.",
        "sec_windows_install": "Install to Windows (Start Menu, Desktop & Installed Apps)",
        "btn_install_win": "Install to Windows",
        "btn_desktop_shortcut": "Create Desktop Shortcut",
        "btn_open_config_dir": "Open Config Folder",
        "btn_uninstall": "Uninstall",
        "install_status_installed": (
            "Status: Installed in Windows at {install_dir}\n"
            "(Available in Start Menu, Installed Apps, and supports Launch with Windows)"
        ),
        "install_status_portable": (
            "Status: Running portable from {base_dir}\n"
            "Click 'Install to Windows' to add Start Menu, Desktop shortcut, and Windows Installed Apps entry."
        ),
        "shortcut_created": "✓ Created Discord RPC Android shortcut on Desktop.",
        "shortcut_failed": "Failed to create Desktop shortcut.",
        "upd_checking": "Checking GitHub Releases for updates...",
        "upd_available": "Update available: v{latest}{size} (current: v{current})",
        "upd_ready_notes": "Version v{latest} is ready on GitHub Releases.",
        "upd_up_to_date": "✓ You are up to date (v{current} • auth: {auth}).",
        "upd_latest_notes": "Latest GitHub release is {tag}.",
        "upd_source_opened": "Running from Python source — opened GitHub Releases in your browser.",
        "upd_downloading": "Downloading v{latest}...",
        "upd_downloading_prog": "Downloading update... {done} / {total} ({pct}%)",
        "upd_download_done": "✓ Download complete! Installing and restarting...",
        "upd_helper_failed": "Failed to launch self-update helper.",
        "upd_error": "Update download error: {err}",
        # Logs tab
        "logs_title": "Activity Logs",
        "btn_clear_logs": "Clear Logs",
        "btn_copy_logs": "Copy Logs",
        # Tray
        "tray_open": "Open Window",
        "tray_toggle": "Start / Stop RPC",
        "tray_updates": "Check for Updates",
        "tray_quit": "Quit",
        # Single instance popup
        "already_running_msg": (
            "Discord RPC Android is already running in the System Tray (bottom-right of your taskbar).\n"
            "Double-click its tray icon to reopen the window."
        ),
    },
    "vi": {
        # Navigation
        "nav_overview": "Tổng quan",
        "nav_games": "Danh sách game",
        "nav_settings": "Cài đặt",
        "nav_updates": "Cập nhật & App",
        "nav_logs": "Nhật ký",
        "lang_label": "NGÔN NGỮ",
        # Sidebar status & actions
        "sb_phone_disconnected": "● Điện thoại: Chưa kết nối",
        "sb_phone_connected": "● {model} ({kind})",
        "sb_waiting_adb": "Đang chờ kết nối USB hoặc Wi-Fi ADB",
        "sb_enable_adb": "Bật Gỡ lỗi USB / Gỡ lỗi không dây",
        "sb_battery_serial": "Pin {battery}% • {serial}",
        "sb_discord_waiting": "● Discord: Đang chờ",
        "sb_discord_connected": "● Discord: Đã kết nối",
        "btn_start_rpc": "Bắt đầu RPC",
        "btn_stop_rpc": "Dừng RPC",
        "btn_open_scrcpy": "Mở scrcpy",
        "btn_hide_tray": "Thu xuống khay",
        # Overview
        "ov_title": "Trạng thái trực tiếp",
        "badge_stopped": "  ĐÃ DỪNG  ",
        "badge_running": "  ĐANG CHẠY  ",
        "btn_view_update": "Xem & Cập nhật",
        "rpc_preview_header": "XEM TRƯỚC DISCORD RICH PRESENCE",
        "rpc_waiting_title": "Đang chờ bạn mở game trên điện thoại Android...",
        "rpc_waiting_state": "Vision chuyên sâu map/đội cho PUBG Mobile • Các game khác hiện gọn 'Đang chơi'",
        "rpc_elapsed": "●  Đã chơi {elapsed}",
        "rpc_device_prefix": "Thiết bị: {text}",
        "rpc_device_disconnected": "Thiết bị: chưa kết nối",
        "metric_adb_title": "KẾT NỐI ADB",
        "metric_adb_disconnected": "Chưa kết nối",
        "metric_adb_waiting": "Đang chờ thiết bị...",
        "metric_adb_connected": "{kind} • Đã kết nối",
        "metric_perf_title": "HIỆU NĂNG & OCR",
        "metric_perf_default_sub": "{threads} luồng • Ưu tiên thấp",
        "metric_perf_ocr_off": "Đã tắt OCR",
        "metric_perf_src": "Nguồn: {src}{settled}",
        "metric_perf_settled": " • Đã khóa trận",
        "metric_app_title": "ỨNG DỤNG ĐANG MỞ",
        "metric_app_none": "Không có",
        "metric_app_not_detected": "Chưa phát hiện",
        "metric_app_not_in_game": "Không trong game",
        "metric_app_unknown": "Không rõ",
        "quick_vision": "PUBG Vision OCR",
        "quick_hidden_scrcpy": "Chạy ẩn scrcpy",
        "quick_reset_timer": "Reset giờ khi vào trận",
        "quick_cpu": "CPU:",
        "recent_activity": "HOẠT ĐỘNG GẦN ĐÂY",
        # Games tab
        "games_title": "Game đã phát hiện & Hỗ trợ",
        "btn_rescan": "Quét lại máy",
        "games_search_ph": "Tìm theo tên game hoặc package (vd: pubg, garena, codm...)",
        "games_empty": "Chưa tìm thấy game nào (kết nối điện thoại Android rồi bấm Quét lại máy).",
        "badge_pubg_vision": " PUBG VISION ",
        "badge_playing_only": " CHỈ ĐANG CHƠI ",
        "src_on_device": "Trên máy",
        # Settings tab
        "settings_title": "Cài đặt (config.json)",
        "sec_perf": "Hiệu năng & Tối ưu CPU",
        "lbl_cpu_preset": "Chế độ CPU",
        "lbl_ocr_threads": "Số luồng CPU cho OCR (ít hơn = đỡ lag hơn)",
        "lbl_low_priority": "Chạy mức ưu tiên thấp (giữ máy tính luôn mượt)",
        "lbl_in_match_interval": "Chu kỳ OCR khi đã ổn định trong trận (giây)",
        "lbl_idle_interval": "Chu kỳ quét ADB khi chờ / tắt màn hình (giây)",
        "sec_app": "Ứng dụng, Ngôn ngữ & Khởi động Windows",
        "lbl_language": "Ngôn ngữ hiển thị (App & Discord RPC)",
        "lbl_start_windows": "Tự khởi động cùng Windows",
        "lbl_start_minimized": "Khởi động thu gọn vào Khay hệ thống",
        "lbl_check_updates": "Tự kiểm tra cập nhật khi mở app",
        "lbl_auto_start": "Tự động bật RPC khi mở app",
        "sec_adb": "Kết nối Android (ADB / Wi-Fi)",
        "lbl_conn_mode": "Chế độ kết nối",
        "lbl_phone_ip": "IP điện thoại dự phòng",
        "lbl_phone_port": "Cổng Wi-Fi ADB",
        "lbl_adb_path": "Đường dẫn adb.exe",
        "lbl_check_interval": "Chu kỳ quét ADB khi đang chơi (giây)",
        "lbl_grace_sec": "Thời gian giữ trạng thái khi chuyển app (giây)",
        "lbl_auto_detect": "Tự nhận diện game mới qua Play Store",
        "sec_vision": "PUBG Mobile Vision OCR & scrcpy",
        "lbl_vis_enabled": "Bật Vision OCR chuyên sâu cho PUBG Mobile",
        "lbl_vis_interval": "Chu kỳ OCR ở sảnh / chuyển cảnh (giây)",
        "lbl_capture_source": "Nguồn lấy khung hình",
        "lbl_scrcpy_auto": "Tự chạy scrcpy khi mở PUBG Mobile",
        "lbl_scrcpy_hidden": "Chạy ẩn scrcpy ngoài màn hình (không hiện cửa sổ)",
        "lbl_scrcpy_fps": "FPS cho scrcpy ẩn (1 FPS nhẹ CPU nhất)",
        "lbl_scrcpy_size": "Độ phân giải scrcpy ẩn",
        "lbl_scrcpy_path": "Đường dẫn scrcpy.exe",
        "sec_display": "Hiển thị Discord Rich Presence",
        "lbl_client_id": "Discord Client ID",
        "lbl_display_type": "Dòng hiển thị trên Discord",
        "lbl_show_dev": "Hiện tên thiết bị trên Discord",
        "lbl_show_bat": "Hiện phần trăm pin trên Discord",
        "lbl_reset_match": "Đặt lại thời gian khi bắt đầu trận mới",
        "btn_browse": "Chọn...",
        "btn_reset_defaults": "Khôi phục mặc định",
        "btn_save_apply": "Lưu & Áp dụng",
        "toast_defaults_loaded": "Đã nạp mặc định (bấm Lưu & Áp dụng để lưu)",
        "toast_saved": "✓ Đã lưu {filename}",
        "toast_invalid_num": "Giá trị số không hợp lệ: {err}",
        # Updates & App tab
        "upd_title": "Cập nhật & Ứng dụng Windows",
        "sec_auto_update": "Tự động cập nhật (GitHub Releases)",
        "upd_current_repo": "Phiên bản hiện tại: v{version} • Kho mã nguồn: {repo}",
        "btn_check_updates": "Kiểm tra cập nhật",
        "btn_download_install": "Tải & Cập nhật ngay",
        "btn_open_releases": "Mở trang Releases",
        "upd_notes_placeholder": "Bấm 'Kiểm tra cập nhật' để xem ghi chú phiên bản mới nhất từ GitHub.",
        "lbl_github_token": "GitHub Token (tùy chọn cho repo riêng tư nếu chưa đăng nhập gh CLI):",
        "btn_save_token": "Lưu Token",
        "toast_token_saved": "✓ Đã lưu GitHub Token vào config.json.",
        "sec_windows_install": "Cài đặt vào Windows (Start Menu, Desktop & Ứng dụng đã cài)",
        "btn_install_win": "Cài vào Windows",
        "btn_desktop_shortcut": "Tạo lối tắt Desktop",
        "btn_open_config_dir": "Mở thư mục cấu hình",
        "btn_uninstall": "Gỡ cài đặt",
        "install_status_installed": (
            "Trạng thái: Đã cài trong Windows tại {install_dir}\n"
            "(Có trong Start Menu, Ứng dụng đã cài và hỗ trợ tự khởi động cùng Windows)"
        ),
        "install_status_portable": (
            "Trạng thái: Đang chạy bản portable tại {base_dir}\n"
            "Bấm 'Cài vào Windows' để thêm vào Start Menu, Desktop và danh sách Ứng dụng Windows."
        ),
        "shortcut_created": "✓ Đã tạo lối tắt Discord RPC Android ngoài Desktop.",
        "shortcut_failed": "Không thể tạo lối tắt ngoài Desktop.",
        "upd_checking": "Đang kiểm tra bản mới trên GitHub Releases...",
        "upd_available": "Có bản mới: v{latest}{size} (hiện tại: v{current})",
        "upd_ready_notes": "Phiên bản v{latest} đã sẵn sàng trên GitHub Releases.",
        "upd_up_to_date": "✓ Bạn đang dùng bản mới nhất (v{current} • xác thực: {auth}).",
        "upd_latest_notes": "Bản phát hành mới nhất trên GitHub là {tag}.",
        "upd_source_opened": "Đang chạy từ mã nguồn Python — đã mở trang GitHub Releases trên trình duyệt.",
        "upd_downloading": "Đang tải v{latest}...",
        "upd_downloading_prog": "Đang tải bản cập nhật... {done} / {total} ({pct}%)",
        "upd_download_done": "✓ Tải xong! Đang cài đặt và khởi động lại...",
        "upd_helper_failed": "Không thể khởi chạy trình tự động cập nhật.",
        "upd_error": "Lỗi tải bản cập nhật: {err}",
        # Logs tab
        "logs_title": "Nhật ký hoạt động",
        "btn_clear_logs": "Xóa nhật ký",
        "btn_copy_logs": "Sao chép",
        # Tray
        "tray_open": "Mở cửa sổ",
        "tray_toggle": "Bắt đầu / Dừng RPC",
        "tray_updates": "Kiểm tra cập nhật",
        "tray_quit": "Thoát",
        # Single instance popup
        "already_running_msg": (
            "Discord RPC Android đang chạy ẩn trong Khay hệ thống (góc dưới bên phải màn hình).\n"
            "Nhấp đúp vào biểu tượng ở khay để mở lại cửa sổ."
        ),
    },
}


def tr(lang: str, key: str, **kwargs: Any) -> str:
    """Translate a GUI/app message key in the requested language ('en' or 'vi')."""
    norm = normalize_language(lang)
    template = _UI_STRINGS.get(norm, _UI_STRINGS["en"]).get(key) or _UI_STRINGS["en"].get(key, key)
    if kwargs:
        try:
            return template.format(**kwargs)
        except Exception:
            return template
    return template
