"""Modern Discord-themed Desktop GUI with System Tray support for Discord RPC Android."""

from __future__ import annotations

import ctypes
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog
from typing import Any, Optional

import customtkinter as ctk
import pystray
from PIL import Image

from core.app_icon import create_brand_icon_image, ensure_ico_file, load_game_icon_image
from core.config import (
    BASE_DIR,
    DEFAULT_CLIENT_ID,
    AppConfig,
    GameRegistry,
    load_config,
    save_config,
)


BG_DARKEST = "#111214"
BG_SIDEBAR = "#1E1F22"
BG_MAIN = "#232428"
BG_CARD = "#2B2D31"
BG_CARD_ALT = "#313338"
BORDER = "#3F4147"
BLURPLE = "#5865F2"
BLURPLE_HOVER = "#4752C4"
GREEN = "#23A55A"
GREEN_HOVER = "#1A8245"
YELLOW = "#F0B232"
RED = "#DA373C"
RED_HOVER = "#B1272B"
TEXT_PRIMARY = "#F2F3F5"
TEXT_MUTED = "#B5BAC1"
TEXT_SUBTLE = "#949BA4"

ctk.set_appearance_mode("dark")


def _enable_win11_dark_titlebar(window: tk.Misc) -> None:
    if sys.platform != "win32":
        return
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), 4)
    except Exception:
        pass


def _format_elapsed(start_ts: Optional[float]) -> str:
    if start_ts is None:
        return "00:00"
    sec = max(0, int(time.time() - start_ts))
    hours, rem = divmod(sec, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


class DiscordRpcApp(ctk.CTk):
    """Desktop control center and live Discord Rich Presence preview window."""

    def __init__(self, config_path: Path | None = None) -> None:
        super().__init__(fg_color=BG_MAIN)
        self.config_path = config_path
        self.config_obj: AppConfig = load_config(config_path)

        self.title("Discord RPC Android")
        self.geometry("1000x680")
        self.minsize(880, 580)
        self._center_window(1000, 680)
        _enable_win11_dark_titlebar(self)

        try:
            ico = ensure_ico_file()
            self.iconbitmap(str(ico))
        except Exception:
            pass

        self._events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._worker_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._running = False
        self._quitting = False
        self._tray_icon: Optional[pystray.Icon] = None
        self._manual_scrcpy_proc: Optional[subprocess.Popen[bytes]] = None

        self._latest_state: dict[str, Any] = {}
        self._current_icon_url: str = ""
        self._icon_cache: dict[str, ctk.CTkImage] = {}
        self._log_lines: list[str] = []
        self._recent_lines: list[str] = []
        self._active_tab = "overview"

        self._brand_ctk = ctk.CTkImage(
            light_image=create_brand_icon_image(128),
            dark_image=create_brand_icon_image(128),
            size=(38, 38),
        )
        self._default_game_ctk = ctk.CTkImage(
            light_image=create_brand_icon_image(160),
            dark_image=create_brand_icon_image(160),
            size=(76, 76),
        )

        self._build_layout()
        self._load_settings_into_form()
        self._start_tray_icon()

        self.protocol("WM_DELETE_WINDOW", self._on_close_requested)
        self.after(150, self._drain_events)
        self.after(1000, self._refresh_timer_tick)
        self.after(300, self._refresh_games_list_async)

        if self.config_obj.auto_start_rpc:
            self.after(250, self.start_rpc)

    def _center_window(self, w: int, h: int) -> None:
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
        self.geometry(f"{w}x{h}+{x}+{y}")

    # ------------------------------------------------------------------ Layout
    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.sidebar = ctk.CTkFrame(self, width=254, corner_radius=0, fg_color=BG_SIDEBAR)
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)
        self.sidebar.grid_columnconfigure(0, weight=1)
        self.sidebar.grid_rowconfigure(5, weight=1)

        # Brand Header
        brand_row = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        brand_row.grid(row=0, column=0, sticky="ew", padx=16, pady=(20, 16))
        ctk.CTkLabel(brand_row, image=self._brand_ctk, text="").pack(side="left", padx=(0, 10))
        brand_text = ctk.CTkFrame(brand_row, fg_color="transparent")
        brand_text.pack(side="left", fill="x")
        ctk.CTkLabel(
            brand_text,
            text="Discord RPC",
            font=ctk.CTkFont("Segoe UI", 16, "bold"),
            text_color=TEXT_PRIMARY,
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            brand_text,
            text="Android • Vision v2.0",
            font=ctk.CTkFont("Segoe UI", 11),
            text_color=TEXT_SUBTLE,
            anchor="w",
        ).pack(anchor="w")

        # Navigation Buttons
        self._nav_buttons: dict[str, ctk.CTkButton] = {}
        nav_items = [
            ("overview", "Tổng quan"),
            ("games", "Danh sách Game"),
            ("settings", "Cài đặt"),
            ("logs", "Nhật ký"),
        ]
        for idx, (key, label) in enumerate(nav_items, start=1):
            btn = ctk.CTkButton(
                self.sidebar,
                text=f"  {label}",
                anchor="w",
                height=38,
                corner_radius=10,
                font=ctk.CTkFont("Segoe UI", 13, "bold"),
                command=lambda k=key: self._switch_tab(k),
            )
            btn.grid(row=idx, column=0, sticky="ew", padx=14, pady=3)
            self._nav_buttons[key] = btn

        # Bottom Status Summary + CTA Controls
        status_card = ctk.CTkFrame(
            self.sidebar,
            fg_color=BG_CARD,
            corner_radius=12,
            border_width=1,
            border_color=BORDER,
        )
        status_card.grid(row=6, column=0, sticky="ew", padx=14, pady=(8, 10))

        self._sb_adb_label = ctk.CTkLabel(
            status_card,
            text="● Điện thoại: Chưa kết nối",
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            text_color=TEXT_MUTED,
            anchor="w",
        )
        self._sb_adb_label.pack(fill="x", padx=12, pady=(10, 2))

        self._sb_battery_label = ctk.CTkLabel(
            status_card,
            text="Chờ USB hoặc Wi-Fi ADB",
            font=ctk.CTkFont("Segoe UI", 11),
            text_color=TEXT_SUBTLE,
            anchor="w",
            wraplength=204,
            justify="left",
        )
        self._sb_battery_label.pack(fill="x", padx=12, pady=(0, 8))

        self._sb_discord_label = ctk.CTkLabel(
            status_card,
            text="● Discord: Đang chờ",
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            text_color=TEXT_MUTED,
            anchor="w",
        )
        self._sb_discord_label.pack(fill="x", padx=12, pady=(0, 10))

        self._toggle_btn = ctk.CTkButton(
            self.sidebar,
            text="Bắt đầu RPC",
            height=42,
            corner_radius=10,
            fg_color=GREEN,
            hover_color=GREEN_HOVER,
            font=ctk.CTkFont("Segoe UI", 13, "bold"),
            command=self.toggle_rpc,
        )
        self._toggle_btn.grid(row=7, column=0, sticky="ew", padx=14, pady=(0, 8))

        bottom_actions = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        bottom_actions.grid(row=8, column=0, sticky="ew", padx=14, pady=(0, 16))
        bottom_actions.grid_columnconfigure((0, 1), weight=1)

        ctk.CTkButton(
            bottom_actions,
            text="Mở scrcpy",
            height=32,
            corner_radius=8,
            fg_color=BG_CARD_ALT,
            hover_color=BORDER,
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=self._launch_visible_scrcpy,
        ).grid(row=0, column=0, sticky="ew", padx=(0, 4))

        ctk.CTkButton(
            bottom_actions,
            text="Ẩn khay",
            height=32,
            corner_radius=8,
            fg_color=BG_CARD_ALT,
            hover_color=BORDER,
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=self._hide_to_tray,
        ).grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # Main Content Container
        self.content = ctk.CTkFrame(self, fg_color=BG_MAIN, corner_radius=0)
        self.content.grid(row=0, column=1, sticky="nsew", padx=20, pady=18)
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)

        self._pages: dict[str, ctk.CTkFrame] = {
            "overview": self._build_overview_page(self.content),
            "games": self._build_games_page(self.content),
            "settings": self._build_settings_page(self.content),
            "logs": self._build_logs_page(self.content),
        }
        self._switch_tab("overview")

    def _switch_tab(self, key: str) -> None:
        self._active_tab = key
        for name, frame in self._pages.items():
            if name == key:
                frame.grid(row=0, column=0, sticky="nsew")
            else:
                frame.grid_forget()

        for name, btn in self._nav_buttons.items():
            if name == key:
                btn.configure(fg_color=BLURPLE, hover_color=BLURPLE_HOVER, text_color="#FFFFFF")
            else:
                btn.configure(fg_color="transparent", hover_color=BG_CARD, text_color=TEXT_MUTED)

    # ------------------------------------------------------------ Overview Tab
    def _build_overview_page(self, parent: ctk.CTkFrame) -> ctk.CTkFrame:
        page = ctk.CTkFrame(parent, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(4, weight=1)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        ctk.CTkLabel(
            header,
            text="Trạng thái trực tiếp",
            font=ctk.CTkFont("Segoe UI", 22, "bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        self._ov_badge = ctk.CTkLabel(
            header,
            text="  CHƯA CHẠY  ",
            corner_radius=8,
            fg_color=BG_CARD_ALT,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            height=26,
        )
        self._ov_badge.pack(side="right")

        # Live Discord Profile Activity Preview Card
        rpc_card = ctk.CTkFrame(
            page,
            fg_color=BG_DARKEST,
            corner_radius=14,
            border_width=1,
            border_color=BORDER,
        )
        rpc_card.grid(row=1, column=0, sticky="ew", pady=(0, 14))
        rpc_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            rpc_card,
            text="XEM TRƯỚC HIỂN THỊ TRÊN DISCORD",
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            text_color=TEXT_SUBTLE,
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="ew", padx=18, pady=(14, 8))

        self._preview_icon_label = ctk.CTkLabel(rpc_card, image=self._default_game_ctk, text="")
        self._preview_icon_label.grid(row=1, column=0, rowspan=4, padx=(18, 16), pady=(0, 18), sticky="n")

        self._preview_title = ctk.CTkLabel(
            rpc_card,
            text="Đang chờ bạn mở game trên điện thoại...",
            font=ctk.CTkFont("Segoe UI", 17, "bold"),
            text_color=TEXT_PRIMARY,
            anchor="w",
        )
        self._preview_title.grid(row=1, column=1, sticky="ew", padx=(0, 18))

        self._preview_state = ctk.CTkLabel(
            rpc_card,
            text="Hãy mở PUBG Mobile, Liên Quân, Honor of Kings, MLBB hoặc CODM",
            font=ctk.CTkFont("Segoe UI", 13),
            text_color=TEXT_MUTED,
            anchor="w",
            wraplength=560,
            justify="left",
        )
        self._preview_state.grid(row=2, column=1, sticky="ew", padx=(0, 18), pady=(2, 2))

        self._preview_timer = ctk.CTkLabel(
            rpc_card,
            text="●  00:00 đã trôi qua",
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            text_color=GREEN,
            anchor="w",
        )
        self._preview_timer.grid(row=3, column=1, sticky="ew", padx=(0, 18), pady=(2, 2))

        self._preview_device = ctk.CTkLabel(
            rpc_card,
            text="Thiết bị: chưa có dữ liệu",
            font=ctk.CTkFont("Segoe UI", 11),
            text_color=TEXT_SUBTLE,
            anchor="w",
        )
        self._preview_device.grid(row=4, column=1, sticky="ew", padx=(0, 18), pady=(0, 16))

        # Telemetry 3-Column Row
        metrics = ctk.CTkFrame(page, fg_color="transparent")
        metrics.grid(row=2, column=0, sticky="ew", pady=(0, 14))
        metrics.grid_columnconfigure((0, 1, 2), weight=1)

        self._m_adb_val, self._m_adb_sub = self._make_metric_card(metrics, 0, "KẾT NỐI ADB", "Chưa kết nối", "Chờ thiết bị...")
        self._m_vis_val, self._m_vis_sub = self._make_metric_card(metrics, 1, "VISION OCR", "Tự động", "scrcpy (ngầm)")
        self._m_app_val, self._m_app_sub = self._make_metric_card(metrics, 2, "APP ĐANG MỞ", "Không có", "Chưa nhận diện")

        # Quick Toggles Card
        toggles = ctk.CTkFrame(page, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER)
        toggles.grid(row=3, column=0, sticky="ew", pady=(0, 14))
        toggles.grid_columnconfigure((0, 1, 2, 3), weight=1)

        self._quick_vision_var = ctk.BooleanVar(value=self.config_obj.vision.enabled)
        self._quick_hidden_var = ctk.BooleanVar(value=self.config_obj.vision.scrcpy.hidden)
        self._quick_reset_var = ctk.BooleanVar(value=self.config_obj.display.reset_timer_on_match)
        self._quick_autostart_var = ctk.BooleanVar(value=self.config_obj.auto_start_rpc)

        ctk.CTkSwitch(
            toggles,
            text="Vision OCR",
            variable=self._quick_vision_var,
            progress_color=BLURPLE,
            command=self._apply_quick_toggles,
        ).grid(row=0, column=0, padx=14, pady=12, sticky="w")

        ctk.CTkSwitch(
            toggles,
            text="scrcpy ngầm",
            variable=self._quick_hidden_var,
            progress_color=BLURPLE,
            command=self._apply_quick_toggles,
        ).grid(row=0, column=1, padx=14, pady=12, sticky="w")

        ctk.CTkSwitch(
            toggles,
            text="Reset giờ trận",
            variable=self._quick_reset_var,
            progress_color=BLURPLE,
            command=self._apply_quick_toggles,
        ).grid(row=0, column=2, padx=14, pady=12, sticky="w")

        ctk.CTkSwitch(
            toggles,
            text="Tự chạy khi mở",
            variable=self._quick_autostart_var,
            progress_color=BLURPLE,
            command=self._apply_quick_toggles,
        ).grid(row=0, column=3, padx=14, pady=12, sticky="w")

        # Recent Activity Card
        recent_card = ctk.CTkFrame(page, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER)
        recent_card.grid(row=4, column=0, sticky="nsew")
        recent_card.grid_columnconfigure(0, weight=1)
        recent_card.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(
            recent_card,
            text="HOẠT ĐỘNG GẦN ĐÂY",
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            text_color=TEXT_SUBTLE,
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 4))

        self._recent_box = ctk.CTkTextbox(
            recent_card,
            fg_color=BG_DARKEST,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont("Consolas", 11),
            corner_radius=8,
            border_width=0,
            activate_scrollbars=True,
        )
        self._recent_box.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self._recent_box.configure(state="disabled")
        return page

    def _make_metric_card(
        self,
        parent: ctk.CTkFrame,
        col: int,
        title: str,
        default_val: str,
        default_sub: str,
    ) -> tuple[ctk.CTkLabel, ctk.CTkLabel]:
        padx = (0, 6) if col == 0 else ((6, 6) if col == 1 else (6, 0))
        card = ctk.CTkFrame(parent, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER)
        card.grid(row=0, column=col, sticky="nsew", padx=padx)
        ctk.CTkLabel(
            card,
            text=title,
            font=ctk.CTkFont("Segoe UI", 10, "bold"),
            text_color=TEXT_SUBTLE,
            anchor="w",
        ).pack(fill="x", padx=14, pady=(10, 2))
        val = ctk.CTkLabel(
            card,
            text=default_val,
            font=ctk.CTkFont("Segoe UI", 15, "bold"),
            text_color=TEXT_PRIMARY,
            anchor="w",
        )
        val.pack(fill="x", padx=14)
        sub = ctk.CTkLabel(
            card,
            text=default_sub,
            font=ctk.CTkFont("Segoe UI", 11),
            text_color=TEXT_SUBTLE,
            anchor="w",
        )
        sub.pack(fill="x", padx=14, pady=(0, 10))
        return val, sub

    # --------------------------------------------------------------- Games Tab
    def _build_games_page(self, parent: ctk.CTkFrame) -> ctk.CTkFrame:
        page = ctk.CTkFrame(parent, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)

        top = ctk.CTkFrame(page, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        top.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            top,
            text="Danh sách Game hỗ trợ & trên điện thoại",
            font=ctk.CTkFont("Segoe UI", 20, "bold"),
            text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkButton(
            top,
            text="Quét lại từ điện thoại",
            height=34,
            corner_radius=8,
            fg_color=BLURPLE,
            hover_color=BLURPLE_HOVER,
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=self._refresh_games_list_async,
        ).grid(row=0, column=1, sticky="e")

        self._game_search_entry = ctk.CTkEntry(
            top,
            placeholder_text="Tìm tên game hoặc package (vd: pubg, kgvn, codm...)",
            height=36,
            fg_color=BG_CARD,
            border_color=BORDER,
        )
        self._game_search_entry.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self._game_search_entry.bind("<KeyRelease>", lambda *_: self._render_games_cards())

        self._games_scroll = ctk.CTkScrollableFrame(
            page,
            fg_color=BG_CARD,
            corner_radius=12,
            border_width=1,
            border_color=BORDER,
        )
        self._games_scroll.grid(row=1, column=0, sticky="nsew")
        self._games_scroll.grid_columnconfigure(0, weight=1)
        self._cached_games_rows: list[dict[str, str]] = []
        return page

    # ------------------------------------------------------------ Settings Tab
    def _build_settings_page(self, parent: ctk.CTkFrame) -> ctk.CTkFrame:
        page = ctk.CTkFrame(parent, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        ctk.CTkLabel(
            header,
            text="Cài đặt (config.json)",
            font=ctk.CTkFont("Segoe UI", 20, "bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        self._settings_toast = ctk.CTkLabel(
            header,
            text="",
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            text_color=GREEN,
        )
        self._settings_toast.pack(side="right", padx=(0, 12))

        scroll = ctk.CTkScrollableFrame(page, fg_color="transparent")
        scroll.grid(row=1, column=0, sticky="nsew")
        scroll.grid_columnconfigure(0, weight=1)

        # Card 1: ADB & Wi-Fi
        c1 = self._make_section_card(scroll, 0, "Kết nối Android (ADB / Wi-Fi)")
        self._s_conn_mode = ctk.StringVar()
        self._s_phone_ip = ctk.StringVar()
        self._s_phone_port = ctk.StringVar()
        self._s_adb_path = ctk.StringVar()
        self._s_check_interval = ctk.StringVar()
        self._s_grace_sec = ctk.StringVar()
        self._s_auto_detect = ctk.BooleanVar()
        self._s_auto_start = ctk.BooleanVar()

        self._add_option_row(c1, 1, "Chế độ kết nối", ctk.CTkOptionMenu(c1, values=["auto", "wifi", "usb"], variable=self._s_conn_mode, fg_color=BG_CARD_ALT, button_color=BLURPLE))
        self._add_entry_row(c1, 2, "IP điện thoại (dự phòng)", self._s_phone_ip)
        self._add_entry_row(c1, 3, "Port Wi-Fi ADB", self._s_phone_port)
        self._add_browse_row(c1, 4, "Đường dẫn adb.exe", self._s_adb_path, [("ADB executable", "adb.exe"), ("All", "*.*")])
        self._add_entry_row(c1, 5, "Chu kỳ kiểm tra (giây)", self._s_check_interval)
        self._add_entry_row(c1, 6, "Thời gian chờ thoát game (giây)", self._s_grace_sec)
        self._add_switch_row(c1, 7, "Tự nhận diện game mới (Play Store)", self._s_auto_detect)
        self._add_switch_row(c1, 8, "Tự chạy RPC khi mở ứng dụng", self._s_auto_start)

        # Card 2: Vision & scrcpy
        c2 = self._make_section_card(scroll, 1, "Vision OCR & scrcpy")
        self._s_vis_enabled = ctk.BooleanVar()
        self._s_vis_interval = ctk.StringVar()
        self._s_scrcpy_mode = ctk.StringVar()
        self._s_scrcpy_auto = ctk.BooleanVar()
        self._s_scrcpy_hidden = ctk.BooleanVar()
        self._s_scrcpy_path = ctk.StringVar()

        self._add_switch_row(c2, 1, "Bật nhận diện sâu (Vision OCR)", self._s_vis_enabled)
        self._add_entry_row(c2, 2, "Chu kỳ quét OCR (giây)", self._s_vis_interval)
        self._add_option_row(c2, 3, "Nguồn chụp khung hình", ctk.CTkOptionMenu(c2, values=["auto", "scrcpy", "adb"], variable=self._s_scrcpy_mode, fg_color=BG_CARD_ALT, button_color=BLURPLE))
        self._add_switch_row(c2, 4, "Tự bật scrcpy khi vào game", self._s_scrcpy_auto)
        self._add_switch_row(c2, 5, "Chạy scrcpy ngầm (không hiện cửa sổ)", self._s_scrcpy_hidden)
        self._add_browse_row(c2, 6, "Đường dẫn scrcpy.exe", self._s_scrcpy_path, [("scrcpy executable", "scrcpy.exe"), ("All", "*.*")])

        # Card 3: Discord Display
        c3 = self._make_section_card(scroll, 2, "Hiển thị trên Discord")
        self._s_client_id = ctk.StringVar()
        self._s_display_type = ctk.StringVar()
        self._s_show_dev = ctk.BooleanVar()
        self._s_show_bat = ctk.BooleanVar()
        self._s_reset_match = ctk.BooleanVar()

        self._add_entry_row(c3, 1, "Discord Client ID", self._s_client_id)
        self._add_option_row(c3, 2, "Kiểu dòng trạng thái Discord", ctk.CTkOptionMenu(c3, values=["details", "name", "state"], variable=self._s_display_type, fg_color=BG_CARD_ALT, button_color=BLURPLE))
        self._add_switch_row(c3, 3, "Hiện tên thiết bị", self._s_show_dev)
        self._add_switch_row(c3, 4, "Hiện % pin", self._s_show_bat)
        self._add_switch_row(c3, 5, "Reset đồng hồ khi vào trận mới", self._s_reset_match)

        footer = ctk.CTkFrame(page, fg_color="transparent")
        footer.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        ctk.CTkButton(
            footer,
            text="Lưu cài đặt & Áp dụng ngay",
            height=40,
            corner_radius=10,
            fg_color=BLURPLE,
            hover_color=BLURPLE_HOVER,
            font=ctk.CTkFont("Segoe UI", 13, "bold"),
            command=self._save_settings_clicked,
        ).pack(side="right")
        return page

    def _make_section_card(self, parent: ctk.CTkFrame, row: int, title: str) -> ctk.CTkFrame:
        card = ctk.CTkFrame(parent, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER)
        card.grid(row=row, column=0, sticky="ew", pady=(0, 12))
        card.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            card,
            text=title,
            font=ctk.CTkFont("Segoe UI", 14, "bold"),
            text_color=TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, columnspan=3, sticky="ew", padx=16, pady=(12, 8))
        return card

    def _add_entry_row(self, card: ctk.CTkFrame, row: int, label: str, var: ctk.StringVar) -> None:
        ctk.CTkLabel(card, text=label, text_color=TEXT_MUTED, anchor="w").grid(row=row, column=0, padx=(16, 12), pady=6, sticky="w")
        ctk.CTkEntry(card, textvariable=var, fg_color=BG_DARKEST, border_color=BORDER).grid(
            row=row, column=1, columnspan=2, padx=(0, 16), pady=6, sticky="ew"
        )

    def _add_option_row(self, card: ctk.CTkFrame, row: int, label: str, widget: ctk.CTkBaseClass) -> None:
        ctk.CTkLabel(card, text=label, text_color=TEXT_MUTED, anchor="w").grid(row=row, column=0, padx=(16, 12), pady=6, sticky="w")
        widget.grid(row=row, column=1, padx=(0, 16), pady=6, sticky="w")

    def _add_switch_row(self, card: ctk.CTkFrame, row: int, label: str, var: ctk.BooleanVar) -> None:
        ctk.CTkLabel(card, text=label, text_color=TEXT_MUTED, anchor="w").grid(row=row, column=0, padx=(16, 12), pady=6, sticky="w")
        ctk.CTkSwitch(card, text="", variable=var, progress_color=BLURPLE).grid(row=row, column=1, padx=(0, 16), pady=6, sticky="w")

    def _add_browse_row(
        self,
        card: ctk.CTkFrame,
        row: int,
        label: str,
        var: ctk.StringVar,
        filetypes: list[tuple[str, str]],
    ) -> None:
        ctk.CTkLabel(card, text=label, text_color=TEXT_MUTED, anchor="w").grid(row=row, column=0, padx=(16, 12), pady=6, sticky="w")
        ctk.CTkEntry(card, textvariable=var, fg_color=BG_DARKEST, border_color=BORDER).grid(
            row=row, column=1, padx=(0, 8), pady=6, sticky="ew"
        )
        ctk.CTkButton(
            card,
            text="Chọn...",
            width=76,
            fg_color=BG_CARD_ALT,
            hover_color=BORDER,
            command=lambda: self._browse_file(var, filetypes),
        ).grid(row=row, column=2, padx=(0, 16), pady=6)

    def _browse_file(self, var: ctk.StringVar, filetypes: list[tuple[str, str]]) -> None:
        chosen = filedialog.askopenfilename(filetypes=filetypes)
        if chosen:
            var.set(chosen)

    # --------------------------------------------------------------- Logs Tab
    def _build_logs_page(self, parent: ctk.CTkFrame) -> ctk.CTkFrame:
        page = ctk.CTkFrame(parent, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)

        top = ctk.CTkFrame(page, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ctk.CTkLabel(
            top,
            text="Nhật ký hoạt động",
            font=ctk.CTkFont("Segoe UI", 20, "bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        ctk.CTkButton(
            top,
            text="Xóa nhật ký",
            width=100,
            height=32,
            fg_color=BG_CARD_ALT,
            hover_color=BORDER,
            command=self._clear_logs,
        ).pack(side="right")

        ctk.CTkButton(
            top,
            text="Copy nhật ký",
            width=110,
            height=32,
            fg_color=BG_CARD_ALT,
            hover_color=BORDER,
            command=self._copy_logs,
        ).pack(side="right", padx=(0, 8))

        self._log_box = ctk.CTkTextbox(
            page,
            fg_color=BG_DARKEST,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont("Consolas", 12),
            corner_radius=12,
            border_width=1,
            border_color=BORDER,
        )
        self._log_box.grid(row=1, column=0, sticky="nsew")
        self._log_box.configure(state="disabled")
        return page

    # -------------------------------------------------------- Config & Actions
    def _load_settings_into_form(self) -> None:
        c = self.config_obj
        self._s_conn_mode.set(c.connection_mode)
        self._s_phone_ip.set(c.phone_ip)
        self._s_phone_port.set(str(c.phone_port))
        self._s_adb_path.set(c.adb_path)
        self._s_check_interval.set(str(c.check_interval_sec))
        self._s_grace_sec.set(str(c.grace_period_sec))
        self._s_auto_detect.set(c.auto_detect_games)
        self._s_auto_start.set(c.auto_start_rpc)

        self._s_vis_enabled.set(c.vision.enabled)
        self._s_vis_interval.set(str(c.vision.interval_sec))
        self._s_scrcpy_mode.set(c.vision.scrcpy.mode)
        self._s_scrcpy_auto.set(c.vision.scrcpy.auto_launch)
        self._s_scrcpy_hidden.set(c.vision.scrcpy.hidden)
        self._s_scrcpy_path.set(c.vision.scrcpy.path)

        self._s_client_id.set(c.client_id)
        self._s_display_type.set(c.display.status_display_type)
        self._s_show_dev.set(c.display.show_device_info)
        self._s_show_bat.set(c.display.show_battery)
        self._s_reset_match.set(c.display.reset_timer_on_match)

        self._quick_vision_var.set(c.vision.enabled)
        self._quick_hidden_var.set(c.vision.scrcpy.hidden)
        self._quick_reset_var.set(c.display.reset_timer_on_match)
        self._quick_autostart_var.set(c.auto_start_rpc)

    def _apply_quick_toggles(self) -> None:
        self.config_obj.vision.enabled = self._quick_vision_var.get()
        self.config_obj.vision.scrcpy.hidden = self._quick_hidden_var.get()
        self.config_obj.display.reset_timer_on_match = self._quick_reset_var.get()
        self.config_obj.auto_start_rpc = self._quick_autostart_var.get()
        save_config(self.config_obj, self.config_path)
        self._load_settings_into_form()
        self._restart_if_running()

    def _save_settings_clicked(self) -> None:
        try:
            c = self.config_obj
            c.connection_mode = self._s_conn_mode.get().strip() or "auto"
            c.phone_ip = self._s_phone_ip.get().strip()
            c.phone_port = max(1, int(float(self._s_phone_port.get().strip() or "5555")))
            c.adb_path = self._s_adb_path.get().strip()
            c.check_interval_sec = max(0.5, float(self._s_check_interval.get().strip() or "1.5"))
            c.grace_period_sec = max(5.0, float(self._s_grace_sec.get().strip() or "45"))
            c.auto_detect_games = self._s_auto_detect.get()
            c.auto_start_rpc = self._s_auto_start.get()

            c.vision.enabled = self._s_vis_enabled.get()
            c.vision.interval_sec = max(0.5, float(self._s_vis_interval.get().strip() or "1.5"))
            c.vision.scrcpy.mode = self._s_scrcpy_mode.get().strip() or "auto"
            c.vision.scrcpy.auto_launch = self._s_scrcpy_auto.get()
            c.vision.scrcpy.hidden = self._s_scrcpy_hidden.get()
            c.vision.scrcpy.path = self._s_scrcpy_path.get().strip()

            c.client_id = self._s_client_id.get().strip() or DEFAULT_CLIENT_ID
            c.display.status_display_type = self._s_display_type.get().strip() or "details"
            c.display.show_device_info = self._s_show_dev.get()
            c.display.show_battery = self._s_show_bat.get()
            c.display.reset_timer_on_match = self._s_reset_match.get()

            saved_to = save_config(c, self.config_path)
            self._load_settings_into_form()
            self._settings_toast.configure(text=f"✓ Đã lưu {saved_to.name}", text_color=GREEN)
            self.after(3000, lambda: self._settings_toast.configure(text=""))
            self._restart_if_running()
        except ValueError as exc:
            self._settings_toast.configure(text=f"Giá trị số chưa hợp lệ: {exc}", text_color=RED)

    def _restart_if_running(self) -> None:
        if self._running:
            self.stop_rpc()
            self.after(250, self.start_rpc)

    # -------------------------------------------------------------- RPC Worker
    def toggle_rpc(self) -> None:
        if self._running:
            self.stop_rpc()
        else:
            self.start_rpc()

    def start_rpc(self) -> None:
        if self._running:
            return
        self._stop_event.clear()
        self._running = True
        self._toggle_btn.configure(text="Dừng RPC", fg_color=RED, hover_color=RED_HOVER)
        self._ov_badge.configure(text="  ĐANG CHẠY  ", fg_color="#1B3A29", text_color=GREEN)
        self._worker_thread = threading.Thread(target=self._run_worker, daemon=True)
        self._worker_thread.start()

    def stop_rpc(self) -> None:
        if not self._running:
            return
        self._running = False
        self._stop_event.set()
        self._toggle_btn.configure(text="Bắt đầu RPC", fg_color=GREEN, hover_color=GREEN_HOVER)
        self._ov_badge.configure(text="  ĐÃ DỪNG  ", fg_color=BG_CARD_ALT, text_color=TEXT_MUTED)
        self._emit_log("[*] Đã dừng Discord RPC.")

    def _emit_log(self, msg: str) -> None:
        self._events.put(("log", msg))

    def _run_worker(self) -> None:
        from core.adb_client import AdbClient
        from core.metadata_resolver import MetadataResolver
        from core.presence import PresenceManager
        from core.screen_grabber import ScreenGrabber
        from core.session import RpcSessionController
        from core.vision import VisionEngine

        config = load_config(self.config_path)
        grabber: Optional[ScreenGrabber] = None
        presence: Optional[PresenceManager] = None
        try:
            adb = AdbClient(
                adb_path=config.adb_path,
                connection_mode=config.connection_mode,
                phone_ip=config.phone_ip,
                phone_port=config.phone_port,
            )
            resolver = MetadataResolver(
                registry=GameRegistry(),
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
                mode=config.vision.scrcpy.mode,
                scrcpy_path=config.vision.scrcpy.path,
                window_title=config.vision.scrcpy.window_title,
                auto_launch=config.vision.scrcpy.auto_launch,
                hidden=config.vision.scrcpy.hidden,
                max_size=config.vision.scrcpy.max_size,
                max_fps=config.vision.scrcpy.max_fps,
                logger=self._emit_log,
            )
            controller = RpcSessionController(
                config=config,
                adb=adb,
                resolver=resolver,
                presence=presence,
                vision=vision,
                screen_grabber=grabber,
                logger=self._emit_log,
                on_state_update=lambda payload: self._events.put(("state", payload)),
            )

            self._emit_log(f"[*] Khởi động Discord RPC (mode={config.connection_mode}, hidden_scrcpy={config.vision.scrcpy.hidden})")
            if presence.connect():
                self._emit_log("[+] Đã kết nối Discord Desktop IPC!")
            else:
                self._emit_log("[!] Chưa kết nối được Discord Desktop (sẽ tự thử lại).")

            while not self._stop_event.is_set():
                controller.tick()
                self._stop_event.wait(config.check_interval_sec)
        except Exception as exc:
            self._emit_log(f"[!] Lỗi worker: {exc}")
        finally:
            if grabber is not None:
                grabber.close()
            if presence is not None:
                presence.clear()
                presence.close()
            self._events.put(("worker_stopped", None))

    def _launch_visible_scrcpy(self) -> None:
        def _worker() -> None:
            from core.adb_client import AdbClient
            from core.screen_grabber import find_scrcpy_executable

            try:
                scrcpy_exe = find_scrcpy_executable(self.config_obj.vision.scrcpy.path)
                if not scrcpy_exe:
                    self._emit_log("[!] Không tìm thấy scrcpy.exe. Hãy kiểm tra đường dẫn trong Cài đặt.")
                    return
                adb = AdbClient(
                    adb_path=self.config_obj.adb_path,
                    connection_mode=self.config_obj.connection_mode,
                    phone_ip=self.config_obj.phone_ip,
                    phone_port=self.config_obj.phone_port,
                )
                serial = adb.ensure_connected()
                if not serial:
                    self._emit_log("[!] Không tìm thấy thiết bị ADB để mở scrcpy.")
                    return
                if self._manual_scrcpy_proc is None or self._manual_scrcpy_proc.poll() is not None:
                    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
                    self._manual_scrcpy_proc = subprocess.Popen(
                        [scrcpy_exe, "-s", serial, "--no-audio"],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=creationflags,
                    )
                    self._emit_log(f"[+] Đã mở cửa sổ scrcpy cho {serial}")
            except Exception as exc:
                self._emit_log(f"[!] Không mở được scrcpy: {exc}")

        threading.Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------- Games List
    def _refresh_games_list_async(self) -> None:
        def _worker() -> None:
            from core.adb_client import AdbClient
            from core.metadata_resolver import MetadataResolver

            rows: list[dict[str, str]] = []
            try:
                registry = GameRegistry()
                resolver = MetadataResolver(
                    registry=registry,
                    auto_detect_games=self.config_obj.auto_detect_games,
                    country=self.config_obj.play_store_country,
                    lang=self.config_obj.play_store_lang,
                )
                detected: set[str] = set()
                try:
                    adb = AdbClient(
                        adb_path=self.config_obj.adb_path,
                        connection_mode=self.config_obj.connection_mode,
                        phone_ip=self.config_obj.phone_ip,
                        phone_port=self.config_obj.phone_port,
                    )
                    if adb.ensure_connected():
                        detected = adb.get_installed_game_packages()
                except Exception:
                    detected = set()

                all_pkgs = sorted(detected | set(registry.all_packages().keys()))
                for pkg in all_pkgs:
                    meta = resolver.resolve(pkg, detected)
                    rows.append(
                        {
                            "package": pkg,
                            "name": meta.name,
                            "detector": meta.detector,
                            "source": "Trên máy" if pkg in detected else "games.json",
                            "icon_url": meta.icon_url,
                        }
                    )
            except Exception as exc:
                self._emit_log(f"[!] Không quét được danh sách game: {exc}")
            self._events.put(("games_list", rows))

        threading.Thread(target=_worker, daemon=True).start()

    def _render_games_cards(self) -> None:
        for child in self._games_scroll.winfo_children():
            child.destroy()

        query = self._game_search_entry.get().strip().lower()
        filtered = [
            row
            for row in self._cached_games_rows
            if not query or query in row["name"].lower() or query in row["package"].lower()
        ]
        if not filtered:
            ctk.CTkLabel(
                self._games_scroll,
                text="Chưa có dữ liệu game (hãy cắm/bật Wi-Fi điện thoại và bấm Quét lại).",
                text_color=TEXT_SUBTLE,
            ).grid(row=0, column=0, pady=24, padx=16)
            return

        detector_colors = {
            "pubg_mobile": "#E09F3E",
            "moba": BLURPLE,
            "codm": "#2EC4B6",
            "generic": BG_CARD_ALT,
        }
        for idx, row in enumerate(filtered):
            card = ctk.CTkFrame(
                self._games_scroll,
                fg_color=BG_DARKEST,
                corner_radius=10,
                border_width=1,
                border_color=BORDER,
            )
            card.grid(row=idx, column=0, sticky="ew", padx=10, pady=5)
            card.grid_columnconfigure(1, weight=1)

            icon_img = self._icon_cache.get(row["icon_url"]) or ctk.CTkImage(
                light_image=create_brand_icon_image(96),
                dark_image=create_brand_icon_image(96),
                size=(40, 40),
            )
            ctk.CTkLabel(card, image=icon_img, text="").grid(row=0, column=0, rowspan=2, padx=(12, 12), pady=10)
            ctk.CTkLabel(
                card,
                text=row["name"],
                font=ctk.CTkFont("Segoe UI", 14, "bold"),
                text_color=TEXT_PRIMARY,
                anchor="w",
            ).grid(row=0, column=1, sticky="ew", pady=(10, 0))
            ctk.CTkLabel(
                card,
                text=row["package"],
                font=ctk.CTkFont("Consolas", 11),
                text_color=TEXT_SUBTLE,
                anchor="w",
            ).grid(row=1, column=1, sticky="ew", pady=(0, 10))

            badge_color = detector_colors.get(row["detector"], BG_CARD_ALT)
            ctk.CTkLabel(
                card,
                text=f" {row['detector'].upper()} ",
                corner_radius=6,
                fg_color=badge_color,
                text_color="#FFFFFF",
                font=ctk.CTkFont("Segoe UI", 10, "bold"),
                height=22,
            ).grid(row=0, column=2, padx=(8, 12), pady=(10, 2), sticky="e")

            src_color = GREEN if row["source"] == "Trên máy" else TEXT_SUBTLE
            ctk.CTkLabel(
                card,
                text=row["source"],
                font=ctk.CTkFont("Segoe UI", 11, "bold"),
                text_color=src_color,
            ).grid(row=1, column=2, padx=(8, 12), pady=(0, 10), sticky="e")

    # ------------------------------------------------------ Event & Icon Loop
    def _drain_events(self) -> None:
        try:
            while True:
                kind, payload = self._events.get_nowait()
                if kind == "log":
                    self._append_log(str(payload))
                elif kind == "state":
                    self._apply_live_state(payload)
                elif kind == "games_list":
                    self._cached_games_rows = list(payload)
                    self._render_games_cards()
                    self._prefetch_row_icons(self._cached_games_rows)
                elif kind == "icon_ready":
                    url, ctk_img = payload
                    self._icon_cache[url] = ctk_img
                    if url == self._current_icon_url:
                        self._preview_icon_label.configure(image=ctk_img)
                    if self._active_tab == "games":
                        self._render_games_cards()
                elif kind == "worker_stopped":
                    self._running = False
                    self._toggle_btn.configure(text="Bắt đầu RPC", fg_color=GREEN, hover_color=GREEN_HOVER)
                    self._ov_badge.configure(text="  ĐÃ DỪNG  ", fg_color=BG_CARD_ALT, text_color=TEXT_MUTED)
        except queue.Empty:
            pass
        if not self._quitting:
            self.after(150, self._drain_events)

    def _prefetch_row_icons(self, rows: list[dict[str, str]]) -> None:
        urls = [r["icon_url"] for r in rows if r.get("icon_url") and r["icon_url"] not in self._icon_cache]
        if not urls:
            return

        def _worker() -> None:
            for url in urls[:20]:
                pil_img = load_game_icon_image(url, size=80)
                ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(40, 40))
                self._events.put(("icon_ready", (url, ctk_img)))

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_live_state(self, st: dict[str, Any]) -> None:
        self._latest_state = st
        adb_ok = bool(st.get("adb_connected"))
        model = st.get("device_model") or "Android"
        kind = st.get("connection_kind") or ""
        serial = st.get("serial") or ""
        battery = st.get("battery")

        if adb_ok:
            self._sb_adb_label.configure(text=f"● {model} ({kind or 'ADB'})", text_color=GREEN)
            bat_str = f"Pin {battery}% • {serial}" if battery is not None else serial
            self._sb_battery_label.configure(text=bat_str)
            self._m_adb_val.configure(text=f"{kind or 'ADB'} • Đã nối", text_color=GREEN)
            self._m_adb_sub.configure(text=f"{model} ({serial})" if serial else model)
        else:
            self._sb_adb_label.configure(text="● Điện thoại: Chưa kết nối", text_color=RED)
            self._sb_battery_label.configure(text=st.get("error") or "Bật USB / Wireless Debugging")
            self._m_adb_val.configure(text="Chưa kết nối", text_color=RED)
            self._m_adb_sub.configure(text="Đang chờ thiết bị...")

        if st.get("discord_connected"):
            self._sb_discord_label.configure(text="● Discord: Đã kết nối", text_color=GREEN)
        else:
            self._sb_discord_label.configure(text="● Discord: Chờ mở app", text_color=YELLOW)

        src = st.get("capture_source") or ("adb" if self.config_obj.vision.enabled else "tắt")
        self._m_vis_val.configure(
            text="Đang bật" if self.config_obj.vision.enabled else "Đang tắt",
            text_color=TEXT_PRIMARY if self.config_obj.vision.enabled else TEXT_SUBTLE,
        )
        self._m_vis_sub.configure(text=f"Nguồn: {src}")

        fg = st.get("foreground_package") or "Không rõ"
        active_game = st.get("active_game") or ""
        detector = st.get("detector") or ""
        self._m_app_val.configure(text=active_game or "Ngoài game", text_color=TEXT_PRIMARY)
        self._m_app_sub.configure(text=f"{fg} ({detector})" if detector else fg)

        if active_game:
            self._preview_title.configure(text=active_game)
            self._preview_state.configure(text=st.get("state") or "Đang chơi trên Android", text_color=TEXT_PRIMARY)
            bat_suffix = f" • {battery}%" if battery is not None else ""
            self._preview_device.configure(text=f"Thiết bị: {model}{bat_suffix}")
            icon_url = st.get("icon_url") or ""
            if icon_url != self._current_icon_url:
                self._current_icon_url = icon_url
                if icon_url in self._icon_cache:
                    self._preview_icon_label.configure(image=self._icon_cache[icon_url])
                elif icon_url:
                    threading.Thread(
                        target=lambda u=icon_url: self._fetch_preview_icon(u),
                        daemon=True,
                    ).start()
                else:
                    self._preview_icon_label.configure(image=self._default_game_ctk)
        else:
            self._current_icon_url = ""
            self._preview_icon_label.configure(image=self._default_game_ctk)
            self._preview_title.configure(text="Đang chờ bạn mở game trên điện thoại...")
            self._preview_state.configure(
                text="Mở PUBG Mobile, Liên Quân, Honor of Kings, MLBB hoặc CODM để hiển thị Rich Presence.",
                text_color=TEXT_MUTED,
            )
            self._preview_device.configure(text=f"Thiết bị: {model}" if adb_ok else "Thiết bị: chưa kết nối")

    def _fetch_preview_icon(self, url: str) -> None:
        pil_img = load_game_icon_image(url, size=152)
        ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(76, 76))
        self._events.put(("icon_ready", (url, ctk_img)))

    def _refresh_timer_tick(self) -> None:
        if self._quitting:
            return
        start_ts = self._latest_state.get("session_start_ts") if self._running else None
        if start_ts is not None:
            self._preview_timer.configure(text=f"●  {_format_elapsed(start_ts)} đã trôi qua", text_color=GREEN)
        else:
            self._preview_timer.configure(text="●  00:00 đã trôi qua", text_color=TEXT_SUBTLE)
        self.after(1000, self._refresh_timer_tick)

    def _append_log(self, msg: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{stamp}] {msg}"
        self._log_lines.append(line)
        if len(self._log_lines) > 500:
            self._log_lines = self._log_lines[-500:]
        self._recent_lines = self._log_lines[-8:]

        self._update_textbox(self._log_box, "\n".join(self._log_lines))
        self._update_textbox(self._recent_box, "\n".join(self._recent_lines))

    @staticmethod
    def _update_textbox(box: ctk.CTkTextbox, content: str) -> None:
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", content)
        box.see("end")
        box.configure(state="disabled")

    def _clear_logs(self) -> None:
        self._log_lines.clear()
        self._recent_lines.clear()
        self._update_textbox(self._log_box, "")
        self._update_textbox(self._recent_box, "")

    def _copy_logs(self) -> None:
        self.clipboard_clear()
        self.clipboard_append("\n".join(self._log_lines))

    # ------------------------------------------------------------ System Tray
    def _start_tray_icon(self) -> None:
        menu = pystray.Menu(
            pystray.MenuItem("Mở cửa sổ", lambda *_: self.after(0, self._show_from_tray), default=True),
            pystray.MenuItem("Bật / Dừng RPC", lambda *_: self.after(0, self.toggle_rpc)),
            pystray.MenuItem("Thoát hẳn", lambda *_: self.after(0, self.quit_app)),
        )
        self._tray_icon = pystray.Icon(
            "DiscordRPCAndroid",
            create_brand_icon_image(64),
            "Discord RPC Android",
            menu,
        )
        threading.Thread(target=self._tray_icon.run, daemon=True).start()

    def _hide_to_tray(self) -> None:
        self._emit_log("[GUI] Đã thu gọn xuống khay hệ thống (nhấp đúp biểu tượng khay để mở lại).")
        self.withdraw()

    def _show_from_tray(self) -> None:
        self.deiconify()
        self.lift()
        self.focus_force()

    def _on_close_requested(self) -> None:
        if self._tray_icon is not None:
            self._hide_to_tray()
        else:
            self.quit_app()

    def quit_app(self) -> None:
        self._quitting = True
        self._running = False
        self._stop_event.set()
        if self._manual_scrcpy_proc is not None and self._manual_scrcpy_proc.poll() is None:
            self._manual_scrcpy_proc.terminate()
        if self._tray_icon is not None:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=1.5)
        self.destroy()


def launch_gui(config_path: Path | None = None) -> int:
    app = DiscordRpcApp(config_path=config_path)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(launch_gui())
