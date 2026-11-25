package com.crisdevil.discordrpc

import java.text.Normalizer

object I18n {
    fun normalizeLang(raw: String?): String {
        val v = (raw ?: "").trim().lowercase()
        return if (v == "vi" || v == "vn" || v.contains("việt") || v.contains("viet")) "vi" else "en"
    }

    fun stripAccents(text: String): String {
        val replaced = text.replace('đ', 'd').replace('Đ', 'D')
        val nfkd = Normalizer.normalize(replaced, Normalizer.Form.NFD)
        return nfkd.replace(Regex("\\p{InCombiningDiacriticalMarks}+"), "")
            .lowercase()
            .replace(Regex("\\s+"), " ")
            .trim()
    }

    fun playingState(lang: String, deviceTag: String = ""): String {
        val base = if (normalizeLang(lang) == "vi") "Đang chơi" else "Playing"
        return if (deviceTag.isNotBlank()) "$base • $deviceTag" else base
    }

    fun pubgScene(scene: String, lang: String): String {
        val vi = normalizeLang(lang) == "vi"
        return when (scene) {
            "LAUNCHING" -> if (vi) "Đang vào game" else "Launching Game"
            "LOBBY" -> if (vi) "Ở sảnh" else "In Lobby"
            "MODE_SELECT" -> if (vi) "Đang chọn map" else "Selecting Map"
            "MATCHMAKING" -> if (vi) "Đang tìm trận" else "Matchmaking"
            "LOADING_MATCH" -> if (vi) "Đang load vào trận" else "Loading Match"
            "IN_MATCH" -> if (vi) "Trong trận" else "In Match"
            "MATCH_RESULTS" -> if (vi) "Tổng kết trận" else "Match Results"
            "RETURNING_LOBBY" -> if (vi) "Đang load ra sảnh" else "Returning to Lobby"
            else -> ""
        }
    }

    fun pubgPlayMode(mode: String, lang: String): String {
        if (normalizeLang(lang) != "vi") return mode
        return when (mode) {
            "Classic" -> "Cổ Điển"
            "Ultimate Royale" -> "Royale Tối Thượng"
            "Arena" -> "Đấu Trường"
            "Payload" -> "Hỏa Lực"
            "Arcade" -> "Giải Trí"
            "Training" -> "Sân Tập"
            "Path of Glory" -> "Con Đường Vinh Quang"
            else -> mode
        }
    }

    fun pubgMap(map: String, lang: String): String {
        if (normalizeLang(lang) != "vi") return map
        return when (map) {
            "Arena (TDM)" -> "Đấu Trường (TDM)"
            "Training Grounds" -> "Khu Huấn Luyện"
            else -> map
        }
    }

    fun pubgRanked(ranked: String, lang: String): String {
        if (normalizeLang(lang) != "vi") return ranked
        return when (ranked) {
            "Ranked" -> "Xếp Hạng"
            "Unranked" -> "Không Xếp Hạng"
            else -> ranked
        }
    }

    private val EN = mapOf(
        "app_subtitle" to "Standalone Android • v2.3.3 (No PC needed)",
        "badge_running" to "RUNNING",
        "badge_stopped" to "STOPPED",
        "preview_header" to "LIVE DISCORD RICH PRESENCE",
        "waiting_game" to "Waiting for you to open a game...",
        "waiting_sub" to "Runs silently in the background • Zero FPS lag",
        "btn_start" to "Start Discord RPC",
        "btn_stop" to "Stop Discord RPC",
        "sec_permissions" to "1. Android Permissions & Battery",
        "usage_ok" to "✓ Usage Access: Granted",
        "usage_missing" to "✕ Usage Access: Required to detect games",
        "btn_grant_usage" to "Grant Usage Access",
        "battery_ok" to "✓ Battery Optimization: Unrestricted",
        "battery_opt" to "! Battery: Tap to allow unrestricted background run",
        "btn_unrestrict_battery" to "Allow Background Run",
        "sec_account" to "2. Discord Account",
        "account_connected" to "✓ Signed in ({user})",
        "account_token_saved" to "✓ Discord token saved",
        "account_missing" to "✕ Not signed in to Discord yet",
        "btn_webview_login" to "Sign In via Discord",
        "btn_paste_token" to "Paste Token",
        "btn_logout" to "Clear",
        "sec_settings" to "3. RPC & PUBG Mobile Settings",
        "lbl_client_id" to "Discord Application Client ID",
        "lbl_grace" to "App-switch grace period (seconds)",
        "sw_auto_detect" to "Auto-detect newly installed games & Play Store icons",
        "sw_pubg_ocr" to "PUBG Mobile 8-stage Screen OCR (uses screen capture)",
        "sw_show_device" to "Show phone model in status",
        "sw_show_battery" to "Show battery % in status",
        "sw_reset_timer" to "Reset timer when entering match",
        "btn_save_settings" to "Save Settings",
        "saved_toast" to "Saved settings!",
        "sec_games" to "4. Installed Games Detected on Phone",
        "btn_rescan_games" to "Rescan",
        "sec_logs" to "5. Recent Activity",
        "need_token_msg" to "Please sign in to Discord or paste your token first.",
        "need_usage_msg" to "Please grant Usage Access permission first so the app can detect games.",
        "dlg_token_title" to "Paste Discord Token",
        "dlg_token_hint" to "Stored privately on your device only.",
        "btn_cancel" to "Cancel",
        "btn_save" to "Save",
        "notif_waiting" to "Monitoring games in background...",
        "notif_stop" to "Stop"
    )

    private val VI = mapOf(
        "app_subtitle" to "Chạy độc lập trên Android • v2.3.3 (Không cần PC)",
        "badge_running" to "ĐANG CHẠY",
        "badge_stopped" to "ĐÃ DỪNG",
        "preview_header" to "XEM TRƯỚC DISCORD RICH PRESENCE",
        "waiting_game" to "Đang chờ bạn mở game trên điện thoại...",
        "waiting_sub" to "Chạy ngầm siêu nhẹ • Không tụt FPS khi chơi game",
        "btn_start" to "Bắt đầu Discord RPC",
        "btn_stop" to "Dừng Discord RPC",
        "sec_permissions" to "1. Quyền hệ thống & Chạy ngầm",
        "usage_ok" to "✓ Quyền truy cập sử dụng: Đã cấp",
        "usage_missing" to "✕ Quyền truy cập sử dụng: Cần bật để nhận diện game",
        "btn_grant_usage" to "Cấp quyền nhận diện game",
        "battery_ok" to "✓ Pin chạy nền: Không hạn chế (Chuẩn)",
        "battery_opt" to "! Pin: Bấm để cho phép chạy ngầm không bị Vivo tắt",
        "btn_unrestrict_battery" to "Cho phép chạy ngầm",
        "sec_account" to "2. Tài khoản Discord",
        "account_connected" to "✓ Đã đăng nhập ({user})",
        "account_token_saved" to "✓ Đã lưu phiên đăng nhập Discord",
        "account_missing" to "✕ Chưa đăng nhập tài khoản Discord",
        "btn_webview_login" to "Đăng nhập Discord",
        "btn_paste_token" to "Dán Token",
        "btn_logout" to "Xóa",
        "sec_settings" to "3. Cài đặt RPC & PUBG Mobile",
        "lbl_client_id" to "Discord Application Client ID",
        "lbl_grace" to "Thời gian giữ trạng thái khi thoát tạm (giây)",
        "sw_auto_detect" to "Tự nhận diện game mới & lấy icon từ CH Play",
        "sw_pubg_ocr" to "PUBG Mobile OCR 8 giai đoạn (cần cấp quyền ghi màn hình)",
        "sw_show_device" to "Hiện tên máy điện thoại trên Discord",
        "sw_show_battery" to "Hiện % pin trên Discord",
        "sw_reset_timer" to "Đặt lại thời gian khi vào trận mới",
        "btn_save_settings" to "Lưu cài đặt",
        "saved_toast" to "Đã lưu cài đặt!",
        "sec_games" to "4. Game đã phát hiện trên điện thoại",
        "btn_rescan_games" to "Quét lại",
        "sec_logs" to "5. Nhật ký hoạt động",
        "need_token_msg" to "Bạn hãy đăng nhập Discord (hoặc dán Token) ở mục 2 trước nhé!",
        "need_usage_msg" to "Bạn hãy cấp Quyền truy cập dữ liệu sử dụng ở mục 1 trước nhé!",
        "dlg_token_title" to "Dán Discord Token",
        "dlg_token_hint" to "Chỉ lưu cục bộ an toàn bên trong máy của bạn.",
        "btn_cancel" to "Hủy",
        "btn_save" to "Lưu",
        "notif_waiting" to "Đang theo dõi game chạy nền...",
        "notif_stop" to "Dừng"
    )

    fun tr(lang: String, key: String): String {
        val map = if (normalizeLang(lang) == "vi") VI else EN
        return map[key] ?: EN[key] ?: key
    }
}
