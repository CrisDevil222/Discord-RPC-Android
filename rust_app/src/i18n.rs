use unicode_normalization::char::is_combining_mark;
use unicode_normalization::UnicodeNormalization;

pub fn normalize_language(raw: &str) -> &'static str {
    let key = raw.trim().to_lowercase();
    match key.as_str() {
        "vi" | "vn" | "vietnamese" | "tiếng việt" | "tieng viet" => "vi",
        _ => "en",
    }
}

pub fn strip_accents(text: &str) -> String {
    let replaced = text.replace('đ', "d").replace('Đ', "D");
    let mut out = String::with_capacity(replaced.len());
    for ch in replaced.nfkd() {
        if !is_combining_mark(ch) {
            out.push(ch);
        }
    }
    out.to_lowercase()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

pub fn preset_key_to_label(key: &str, lang: &str) -> &'static str {
    let vi = normalize_language(lang) == "vi";
    match key.trim().to_lowercase().as_str() {
        "eco" => if vi { "Siêu nhẹ CPU" } else { "Eco CPU" },
        "fast" => if vi { "Nhanh" } else { "Fast" },
        _ => if vi { "Cân bằng" } else { "Balanced" },
    }
}

pub fn translate_playing_state(lang: &str, device_tag: &str) -> String {
    let base = if normalize_language(lang) == "vi" {
        "Đang chơi"
    } else {
        "Playing"
    };
    if device_tag.trim().is_empty() {
        base.to_string()
    } else {
        format!("{} • {}", base, device_tag.trim())
    }
}

pub fn translate_pubg_scene(scene: &str, lang: &str) -> &'static str {
    let vi = normalize_language(lang) == "vi";
    match scene {
        "LAUNCHING" => if vi { "Đang vào game" } else { "Launching Game" },
        "LOBBY" => if vi { "Ở sảnh" } else { "In Lobby" },
        "MODE_SELECT" => if vi { "Đang chọn map" } else { "Selecting Map" },
        "MATCHMAKING" => if vi { "Đang tìm trận" } else { "Matchmaking" },
        "LOADING_MATCH" | "LOADING" => if vi { "Đang load vào trận" } else { "Loading Match" },
        "IN_MATCH" => if vi { "Trong trận" } else { "In Match" },
        "MATCH_RESULTS" => if vi { "Tổng kết trận" } else { "Match Results" },
        "RETURNING_LOBBY" => if vi { "Đang load ra sảnh" } else { "Returning to Lobby" },
        _ => "",
    }
}

pub fn translate_pubg_play_mode(mode: &str, lang: &str) -> String {
    if normalize_language(lang) != "vi" {
        return mode.to_string();
    }
    match mode {
        "Classic" => "Cổ Điển",
        "Ultimate Royale" => "Royale Tối Thượng",
        "Arena" => "Đấu Trường",
        "Metro Royale" => "Metro Royale",
        "World of Wonder" => "World of Wonder",
        "Path of Glory" => "Con Đường Vinh Quang",
        "Payload" => "Hỏa Lực",
        "Arcade" => "Giải Trí",
        "Training" => "Sân Tập",
        other => other,
    }
    .to_string()
}

pub fn translate_pubg_map(map_name: &str, lang: &str) -> String {
    if normalize_language(lang) != "vi" {
        return map_name.to_string();
    }
    match map_name {
        "Arena (TDM)" => "Đấu Trường (TDM)",
        "Training Grounds" => "Khu Huấn Luyện",
        other => other,
    }
    .to_string()
}

pub fn translate_pubg_event(event_name: &str, lang: &str) -> String {
    if normalize_language(lang) != "vi" {
        return event_name.to_string();
    }
    match event_name {
        "Arctic Chronicles" => "Sử Thi Băng Giá",
        "Aftermath" => "Hậu Tận Thế",
        other => other,
    }
    .to_string()
}

pub fn translate_pubg_event_fallback(lang: &str) -> &'static str {
    if normalize_language(lang) == "vi" {
        "Sự kiện"
    } else {
        "Event"
    }
}

pub fn translate_pubg_ranked(ranked: &str, lang: &str) -> String {
    if normalize_language(lang) != "vi" {
        return ranked.to_string();
    }
    match ranked {
        "Ranked" => "Xếp Hạng",
        "Unranked" => "Không Xếp Hạng",
        other => other,
    }
    .to_string()
}

pub fn translate_pubg_team_fallback(lang: &str) -> &'static str {
    if normalize_language(lang) == "vi" {
        "Đội"
    } else {
        "Team"
    }
}

pub fn tr(lang: &str, key: &str) -> &'static str {
    let vi = normalize_language(lang) == "vi";
    match key {
        "nav_overview" => if vi { "Tổng quan" } else { "Overview" },
        "nav_games" => if vi { "Danh sách game" } else { "Games" },
        "nav_settings" => if vi { "Cài đặt" } else { "Settings" },
        "nav_updates" => if vi { "Cập nhật & App" } else { "Updates & App" },
        "nav_logs" => if vi { "Nhật ký" } else { "Logs" },
        "lang_label" => if vi { "NGÔN NGỮ" } else { "LANGUAGE" },
        "sb_phone_disconnected" => if vi { "● Điện thoại: Chưa kết nối" } else { "● Phone: Disconnected" },
        "sb_waiting_adb" => if vi { "Bật Gỡ lỗi USB / Gỡ lỗi không dây" } else { "Enable USB / Wireless Debugging" },
        "sb_discord_waiting" => if vi { "● Discord: Đang chờ" } else { "● Discord: Waiting" },
        "sb_discord_connected" => if vi { "● Discord: Đã kết nối" } else { "● Discord: Connected" },
        "btn_start_rpc" => if vi { "Bắt đầu RPC" } else { "Start RPC" },
        "btn_stop_rpc" => if vi { "Dừng RPC" } else { "Stop RPC" },
        "btn_open_scrcpy" => if vi { "Mở scrcpy" } else { "Open scrcpy" },
        "btn_hide_tray" => if vi { "Thu xuống khay" } else { "Hide to Tray" },
        "ov_title" => if vi { "Trạng thái trực tiếp (Rust Engine)" } else { "Live Status (Rust Engine)" },
        "badge_stopped" => if vi { "ĐÃ DỪNG" } else { "STOPPED" },
        "badge_running" => if vi { "ĐANG CHẠY" } else { "RUNNING" },
        "rpc_preview_header" => if vi { "XEM TRƯỚC DISCORD RICH PRESENCE" } else { "DISCORD RICH PRESENCE PREVIEW" },
        "rpc_waiting_title" => if vi { "Đang chờ bạn mở game trên điện thoại Android..." } else { "Waiting for a game on your Android phone..." },
        "rpc_waiting_state" => if vi { "Vision OCR 8 giai đoạn cho PUBG Mobile • Các game khác hiện gọn 'Đang chơi'" } else { "Deep 8-stage ONNX Vision for PUBG Mobile • Clean 'Playing' status for all other games" },
        "metric_adb_title" => if vi { "KẾT NỐI ADB" } else { "ADB CONNECTION" },
        "metric_adb_disconnected" => if vi { "Chưa kết nối" } else { "Disconnected" },
        "metric_adb_waiting" => if vi { "Đang chờ thiết bị..." } else { "Waiting for device..." },
        "metric_perf_title" => if vi { "HIỆU NĂNG & OCR" } else { "PERFORMANCE & OCR" },
        "metric_app_title" => if vi { "ỨNG DỤNG ĐANG MỞ" } else { "ACTIVE APP" },
        "metric_app_not_in_game" => if vi { "Không trong game" } else { "Not in game" },
        "quick_vision" => "PUBG Vision OCR",
        "quick_hidden_scrcpy" => if vi { "Chạy ẩn scrcpy" } else { "Hidden scrcpy" },
        "quick_reset_timer" => if vi { "Reset giờ vào trận" } else { "Reset match timer" },
        "recent_activity" => if vi { "HOẠT ĐỘNG GẦN ĐÂY" } else { "RECENT ACTIVITY" },
        "games_title" => if vi { "Game đã phát hiện & Hỗ trợ" } else { "Detected & Supported Games" },
        "btn_rescan" => if vi { "Quét lại máy" } else { "Rescan Device" },
        "settings_title" => if vi { "Cài đặt (config.json)" } else { "Settings (config.json)" },
        "btn_save_apply" => if vi { "Lưu & Áp dụng" } else { "Save & Apply" },
        "btn_reset_defaults" => if vi { "Khôi phục mặc định" } else { "Reset Defaults" },
        "upd_title" => if vi { "Cập nhật & Ứng dụng Windows" } else { "Updates & Windows App" },
        "btn_check_updates" => if vi { "Kiểm tra cập nhật" } else { "Check for Updates" },
        "btn_download_install" => if vi { "Tải & Cập nhật ngay" } else { "Download & Install Update" },
        "btn_open_releases" => if vi { "Mở trang Releases" } else { "Open Releases Page" },
        "btn_install_win" => if vi { "Cài vào Windows" } else { "Install to Windows" },
        "btn_desktop_shortcut" => if vi { "Tạo lối tắt Desktop" } else { "Create Desktop Shortcut" },
        "btn_open_config_dir" => if vi { "Mở thư mục cấu hình" } else { "Open Config Folder" },
        "btn_uninstall" => if vi { "Gỡ cài đặt" } else { "Uninstall" },
        "logs_title" => if vi { "Nhật ký hoạt động" } else { "Activity Logs" },
        "btn_clear_logs" => if vi { "Xóa nhật ký" } else { "Clear Logs" },
        "tray_open" => if vi { "Mở cửa sổ" } else { "Open Window" },
        "tray_toggle" => if vi { "Bắt đầu / Dừng RPC" } else { "Start / Stop RPC" },
        "tray_quit" => if vi { "Thoát" } else { "Quit" },
        "already_running_msg" => if vi {
            "Discord RPC Android đang chạy trong Khay hệ thống (góc dưới bên phải màn hình)."
        } else {
            "Discord RPC Android is already running in the System Tray (bottom-right of your taskbar)."
        },
        _ => "",
    }
}
