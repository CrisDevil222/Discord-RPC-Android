"""Modern Discord-themed Bilingual (EN / VI) Desktop GUI with System Tray, Auto-Updater, and Low-CPU idle mode."""

from __future__ import annotations

import ctypes
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import filedialog
from typing import Any, Optional

import customtkinter as ctk
import pystray

from core.app_icon import create_brand_icon_image, ensure_ico_file, load_game_icon_image
from core.config import (
    BASE_DIR,
    DEFAULT_CLIENT_ID,
    PERFORMANCE_PRESETS,
    AppConfig,
    GameRegistry,
    apply_performance_preset,
    load_config,
    save_config,
)
from core.i18n import (
    LANGUAGE_LABELS,
    language_to_label,
    normalize_language,
    preset_key_to_label,
    preset_label_to_key,
    preset_labels_for_language,
    tr,
    translate_playing_state,
)
from core.updater import UpdateInfo, check_for_updates, download_update_asset, launch_self_update_helper
from core.version import APP_NAME, APP_VERSION, EXE_ASSET_NAME, GITHUB_REPO
from core.windows_app import (
    create_windows_shortcut,
    get_desktop_shortcut_path,
    get_install_dir,
    install_to_windows,
    is_installed_in_windows,
    is_startup_enabled,
    open_folder_in_explorer,
    set_process_low_priority,
    set_startup_enabled,
    uninstall_from_windows,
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


def _format_mb(size_bytes: int) -> str:
    if size_bytes <= 0:
        return ""
    return f"{size_bytes / (1024 * 1024):.1f} MB"


class DiscordRpcApp(ctk.CTk):
    """Desktop control center, live Discord preview, settings manager, and auto-updater."""

    def __init__(self, config_path: Path | None = None, start_minimized: bool = False) -> None:
        super().__init__(fg_color=BG_MAIN)
        self.config_path = config_path
        self.config_obj: AppConfig = load_config(config_path)
        self._lang: str = normalize_language(self.config_obj.language)
        set_process_low_priority(self.config_obj.performance.low_priority_process)

        self.title(f"{APP_NAME} v{APP_VERSION}")
        self.geometry("1040x700")
        self.minsize(900, 600)
        self._center_window(1040, 700)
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
        self._in_tray = False
        self._tray_icon: Optional[pystray.Icon] = None
        self._manual_scrcpy_proc: Optional[subprocess.Popen[bytes]] = None

        self._latest_state: dict[str, Any] = {}
        self._label_cache: dict[int, tuple[str, Optional[str]]] = {}
        self._current_icon_url: str = ""
        self._icon_cache: dict[str, ctk.CTkImage] = {}
        self._log_lines: list[str] = []
        self._recent_lines: list[str] = []
        self._active_tab = "overview"
        self._latest_update_info: Optional[UpdateInfo] = None
        self._updating_now = False
        self._cached_games_rows: list[dict[str, Any]] = []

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
        self._refresh_install_status_ui()
        self._start_tray_icon()

        self.protocol("WM_DELETE_WINDOW", self._on_close_requested)
        self.after(250, self._drain_events)
        self.after(1000, self._refresh_timer_tick)
        self.after(400, self._refresh_games_list_async)

        if self.config_obj.auto_start_rpc:
            self.after(250, self.start_rpc)

        if self.config_obj.updates.check_on_startup:
            self.after(3000, lambda: self._check_updates_async(silent_if_latest=True))

        if start_minimized:
            self.after(80, self._hide_to_tray)

    def _t(self, key: str, **kwargs: Any) -> str:
        return tr(self._lang, key, **kwargs)

    def _center_window(self, w: int, h: int) -> None:
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
        self.geometry(f"{w}x{h}+{x}+{y}")

    def _set_label(self, widget: ctk.CTkLabel, text: str, text_color: Optional[str] = None) -> None:
        """Only call Tk `.configure()` when text or color actually changed (saves CPU)."""
        key = id(widget)
        sig = (text, text_color)
        if self._label_cache.get(key) == sig:
            return
        self._label_cache[key] = sig
        if text_color is not None:
            widget.configure(text=text, text_color=text_color)
        else:
            widget.configure(text=text)

    # ------------------------------------------------------------------ Layout
    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.sidebar = ctk.CTkFrame(self, width=258, corner_radius=0, fg_color=BG_SIDEBAR)
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)
        self.sidebar.grid_columnconfigure(0, weight=1)
        self.sidebar.grid_rowconfigure(6, weight=1)

        # Brand Header
        brand_row = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        brand_row.grid(row=0, column=0, sticky="ew", padx=16, pady=(20, 14))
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
            text=f"Android • v{APP_VERSION}",
            font=ctk.CTkFont("Segoe UI", 11),
            text_color=TEXT_SUBTLE,
            anchor="w",
        ).pack(anchor="w")

        # Navigation Buttons
        self._nav_buttons: dict[str, ctk.CTkButton] = {}
        nav_items = [
            ("overview", self._t("nav_overview")),
            ("games", self._t("nav_games")),
            ("settings", self._t("nav_settings")),
            ("updates", self._t("nav_updates")),
            ("logs", self._t("nav_logs")),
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

        # Quick Language Switcher (EN / VI)
        lang_wrap = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        lang_wrap.grid(row=7, column=0, sticky="ew", padx=14, pady=(4, 6))
        ctk.CTkLabel(
            lang_wrap,
            text=self._t("lang_label"),
            font=ctk.CTkFont("Segoe UI", 10, "bold"),
            text_color=TEXT_SUBTLE,
            anchor="w",
        ).pack(fill="x", padx=2, pady=(0, 4))
        self._sb_lang_seg = ctk.CTkSegmentedButton(
            lang_wrap,
            values=list(LANGUAGE_LABELS.values()),
            height=30,
            corner_radius=8,
            fg_color=BG_CARD,
            selected_color=BLURPLE,
            selected_hover_color=BLURPLE_HOVER,
            unselected_color=BG_CARD,
            unselected_hover_color=BG_CARD_ALT,
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=self._on_sidebar_language_clicked,
        )
        self._sb_lang_seg.set(language_to_label(self._lang))
        self._sb_lang_seg.pack(fill="x")

        # Bottom Status Summary + CTA Controls
        status_card = ctk.CTkFrame(
            self.sidebar,
            fg_color=BG_CARD,
            corner_radius=12,
            border_width=1,
            border_color=BORDER,
        )
        status_card.grid(row=8, column=0, sticky="ew", padx=14, pady=(4, 10))

        self._sb_adb_label = ctk.CTkLabel(
            status_card,
            text=self._t("sb_phone_disconnected"),
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            text_color=TEXT_MUTED,
            anchor="w",
        )
        self._sb_adb_label.pack(fill="x", padx=12, pady=(10, 2))

        self._sb_battery_label = ctk.CTkLabel(
            status_card,
            text=self._t("sb_waiting_adb"),
            font=ctk.CTkFont("Segoe UI", 11),
            text_color=TEXT_SUBTLE,
            anchor="w",
            wraplength=208,
            justify="left",
        )
        self._sb_battery_label.pack(fill="x", padx=12, pady=(0, 8))

        self._sb_discord_label = ctk.CTkLabel(
            status_card,
            text=self._t("sb_discord_waiting"),
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            text_color=TEXT_MUTED,
            anchor="w",
        )
        self._sb_discord_label.pack(fill="x", padx=12, pady=(0, 10))

        self._toggle_btn = ctk.CTkButton(
            self.sidebar,
            text=self._t("btn_start_rpc"),
            height=42,
            corner_radius=10,
            fg_color=GREEN,
            hover_color=GREEN_HOVER,
            font=ctk.CTkFont("Segoe UI", 13, "bold"),
            command=self.toggle_rpc,
        )
        self._toggle_btn.grid(row=9, column=0, sticky="ew", padx=14, pady=(0, 8))

        bottom_actions = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        bottom_actions.grid(row=10, column=0, sticky="ew", padx=14, pady=(0, 16))
        bottom_actions.grid_columnconfigure((0, 1), weight=1)

        ctk.CTkButton(
            bottom_actions,
            text=self._t("btn_open_scrcpy"),
            height=32,
            corner_radius=8,
            fg_color=BG_CARD_ALT,
            hover_color=BORDER,
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=self._launch_visible_scrcpy,
        ).grid(row=0, column=0, sticky="ew", padx=(0, 4))

        ctk.CTkButton(
            bottom_actions,
            text=self._t("btn_hide_tray"),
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
            "updates": self._build_updates_page(self.content),
            "logs": self._build_logs_page(self.content),
        }
        self._switch_tab(self._active_tab)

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

    def _on_sidebar_language_clicked(self, chosen_label: str) -> None:
        new_lang = normalize_language(chosen_label)
        if new_lang == self._lang:
            return
        self.after(10, lambda nl=new_lang: self._apply_language_change(nl, save_and_restart=True))

    def _apply_language_change(self, new_lang: str, save_and_restart: bool = True) -> None:
        norm = normalize_language(new_lang)
        self._lang = norm
        self.config_obj.language = norm
        if save_and_restart:
            save_config(self.config_obj, self.config_path)

        prev_tab = self._active_tab
        prev_search = ""
        try:
            prev_search = self._game_search_entry.get()
        except Exception:
            pass

        self.sidebar.destroy()
        self.content.destroy()
        self._label_cache.clear()
        self._current_icon_url = ""

        self._build_layout()
        self._load_settings_into_form()
        self._refresh_install_status_ui()
        self._sync_running_state_ui()
        self._switch_tab(prev_tab)

        if prev_search:
            self._game_search_entry.insert(0, prev_search)
        self._render_games_cards()

        self._set_textbox_text(self._log_box, "\n".join(self._log_lines))
        self._set_textbox_text(self._recent_box, "\n".join(self._recent_lines))

        if self._latest_state:
            self._apply_live_state(self._latest_state)
        self._update_preview_timer_once()

        if self._latest_update_info is not None:
            self._handle_update_checked(self._latest_update_info, silent_if_latest=True)

        self._refresh_tray_menu()

        if save_and_restart:
            self._emit_log(f"[Language] Switched display language to {language_to_label(norm)}")
            self._restart_if_running()

    def _sync_running_state_ui(self) -> None:
        if self._running:
            self._toggle_btn.configure(text=self._t("btn_stop_rpc"), fg_color=RED, hover_color=RED_HOVER)
            self._ov_badge.configure(text=self._t("badge_running"), fg_color="#1B3A29", text_color=GREEN)
        else:
            self._toggle_btn.configure(text=self._t("btn_start_rpc"), fg_color=GREEN, hover_color=GREEN_HOVER)
            self._ov_badge.configure(text=self._t("badge_stopped"), fg_color=BG_CARD_ALT, text_color=TEXT_MUTED)

    # ------------------------------------------------------------ Overview Tab
    def _build_overview_page(self, parent: ctk.CTkFrame) -> ctk.CTkFrame:
        page = ctk.CTkFrame(parent, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(5, weight=1)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        ctk.CTkLabel(
            header,
            text=self._t("ov_title"),
            font=ctk.CTkFont("Segoe UI", 22, "bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        self._ov_badge = ctk.CTkLabel(
            header,
            text=self._t("badge_stopped"),
            corner_radius=8,
            fg_color=BG_CARD_ALT,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            height=26,
        )
        self._ov_badge.pack(side="right")

        # Update Notification Banner (shown only when newer release exists)
        self._update_banner = ctk.CTkFrame(
            page,
            fg_color="#222B4A",
            corner_radius=10,
            border_width=1,
            border_color=BLURPLE,
        )
        self._update_banner.grid_columnconfigure(0, weight=1)
        self._update_banner_lbl = ctk.CTkLabel(
            self._update_banner,
            text="",
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            text_color=TEXT_PRIMARY,
            anchor="w",
        )
        self._update_banner_lbl.grid(row=0, column=0, sticky="ew", padx=14, pady=9)
        ctk.CTkButton(
            self._update_banner,
            text=self._t("btn_view_update"),
            width=126,
            height=28,
            corner_radius=8,
            fg_color=BLURPLE,
            hover_color=BLURPLE_HOVER,
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=lambda: self._switch_tab("updates"),
        ).grid(row=0, column=1, padx=(0, 10), pady=8)

        # Live Discord Profile Activity Preview Card
        rpc_card = ctk.CTkFrame(
            page,
            fg_color=BG_DARKEST,
            corner_radius=14,
            border_width=1,
            border_color=BORDER,
        )
        rpc_card.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        rpc_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            rpc_card,
            text=self._t("rpc_preview_header"),
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            text_color=TEXT_SUBTLE,
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="ew", padx=18, pady=(14, 8))

        self._preview_icon_label = ctk.CTkLabel(rpc_card, image=self._default_game_ctk, text="")
        self._preview_icon_label.grid(row=1, column=0, rowspan=4, padx=(18, 16), pady=(0, 18), sticky="n")

        self._preview_title = ctk.CTkLabel(
            rpc_card,
            text=self._t("rpc_waiting_title"),
            font=ctk.CTkFont("Segoe UI", 17, "bold"),
            text_color=TEXT_PRIMARY,
            anchor="w",
        )
        self._preview_title.grid(row=1, column=1, sticky="ew", padx=(0, 18))

        self._preview_state = ctk.CTkLabel(
            rpc_card,
            text=self._t("rpc_waiting_state"),
            font=ctk.CTkFont("Segoe UI", 13),
            text_color=TEXT_MUTED,
            anchor="w",
            wraplength=560,
            justify="left",
        )
        self._preview_state.grid(row=2, column=1, sticky="ew", padx=(0, 18), pady=(2, 2))

        self._preview_timer = ctk.CTkLabel(
            rpc_card,
            text=self._t("rpc_elapsed", elapsed="00:00"),
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            text_color=GREEN,
            anchor="w",
        )
        self._preview_timer.grid(row=3, column=1, sticky="ew", padx=(0, 18), pady=(2, 14))

        self._preview_device = ctk.CTkLabel(
            rpc_card,
            text="",
            font=ctk.CTkFont("Segoe UI", 11),
            text_color=TEXT_SUBTLE,
            anchor="w",
        )
        self._preview_device.grid(row=4, column=1, sticky="ew", padx=(0, 18), pady=(0, 16))
        self._sync_preview_device_visibility()

        # Telemetry 3-Column Row
        metrics = ctk.CTkFrame(page, fg_color="transparent")
        metrics.grid(row=3, column=0, sticky="ew", pady=(0, 12))
        metrics.grid_columnconfigure((0, 1, 2), weight=1)

        self._m_adb_val, self._m_adb_sub = self._make_metric_card(
            metrics,
            0,
            self._t("metric_adb_title"),
            self._t("metric_adb_disconnected"),
            self._t("metric_adb_waiting"),
        )
        self._m_vis_val, self._m_vis_sub = self._make_metric_card(
            metrics,
            1,
            self._t("metric_perf_title"),
            preset_key_to_label(self.config_obj.performance.preset, self._lang),
            self._t("metric_perf_default_sub", threads=self.config_obj.performance.ocr_threads),
        )
        self._m_app_val, self._m_app_sub = self._make_metric_card(
            metrics,
            2,
            self._t("metric_app_title"),
            self._t("metric_app_none"),
            self._t("metric_app_not_detected"),
        )

        # Quick Toggles + CPU Preset Bar
        toggles = ctk.CTkFrame(page, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER)
        toggles.grid(row=4, column=0, sticky="ew", pady=(0, 12))
        toggles.grid_columnconfigure((0, 1, 2, 3), weight=1)

        self._quick_vision_var = ctk.BooleanVar(value=self.config_obj.vision.enabled)
        self._quick_hidden_var = ctk.BooleanVar(value=self.config_obj.vision.scrcpy.hidden)
        self._quick_reset_var = ctk.BooleanVar(value=self.config_obj.display.reset_timer_on_match)
        self._quick_preset_var = ctk.StringVar(
            value=preset_key_to_label(self.config_obj.performance.preset, self._lang)
        )

        ctk.CTkSwitch(
            toggles,
            text=self._t("quick_vision"),
            variable=self._quick_vision_var,
            progress_color=BLURPLE,
            command=self._apply_quick_toggles,
        ).grid(row=0, column=0, padx=12, pady=12, sticky="w")

        ctk.CTkSwitch(
            toggles,
            text=self._t("quick_hidden_scrcpy"),
            variable=self._quick_hidden_var,
            progress_color=BLURPLE,
            command=self._apply_quick_toggles,
        ).grid(row=0, column=1, padx=10, pady=12, sticky="w")

        ctk.CTkSwitch(
            toggles,
            text=self._t("quick_reset_timer"),
            variable=self._quick_reset_var,
            progress_color=BLURPLE,
            command=self._apply_quick_toggles,
        ).grid(row=0, column=2, padx=10, pady=12, sticky="w")

        preset_wrap = ctk.CTkFrame(toggles, fg_color="transparent")
        preset_wrap.grid(row=0, column=3, padx=12, pady=8, sticky="e")
        ctk.CTkLabel(
            preset_wrap,
            text=self._t("quick_cpu"),
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            text_color=TEXT_SUBTLE,
        ).pack(side="left", padx=(0, 6))
        ctk.CTkOptionMenu(
            preset_wrap,
            values=preset_labels_for_language(self._lang),
            variable=self._quick_preset_var,
            width=128,
            height=28,
            fg_color=BG_CARD_ALT,
            button_color=BLURPLE,
            command=self._on_quick_preset_selected,
        ).pack(side="left")

        # Recent Activity Card
        recent_card = ctk.CTkFrame(page, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER)
        recent_card.grid(row=5, column=0, sticky="nsew")
        recent_card.grid_columnconfigure(0, weight=1)
        recent_card.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(
            recent_card,
            text=self._t("recent_activity"),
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

    def _sync_preview_device_visibility(self) -> None:
        show_meta = self.config_obj.display.show_device_info or self.config_obj.display.show_battery
        if show_meta:
            self._preview_timer.grid_configure(pady=(2, 2))
            self._preview_device.grid()
        else:
            self._preview_device.grid_remove()
            self._preview_timer.grid_configure(pady=(4, 16))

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
            text=self._t("games_title"),
            font=ctk.CTkFont("Segoe UI", 20, "bold"),
            text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkButton(
            top,
            text=self._t("btn_rescan"),
            height=34,
            corner_radius=8,
            fg_color=BLURPLE,
            hover_color=BLURPLE_HOVER,
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=self._refresh_games_list_async,
        ).grid(row=0, column=1, sticky="e")

        self._game_search_entry = ctk.CTkEntry(
            top,
            placeholder_text=self._t("games_search_ph"),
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
            text=self._t("settings_title"),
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

        # Card 1: Performance & CPU Saver
        c_perf = self._make_section_card(scroll, 0, self._t("sec_perf"))
        self._s_perf_preset = ctk.StringVar()
        self._s_ocr_threads = ctk.StringVar()
        self._s_low_priority = ctk.BooleanVar()
        self._s_in_match_interval = ctk.StringVar()
        self._s_idle_interval = ctk.StringVar()

        self._add_option_row(
            c_perf,
            1,
            self._t("lbl_cpu_preset"),
            ctk.CTkOptionMenu(
                c_perf,
                values=preset_labels_for_language(self._lang),
                variable=self._s_perf_preset,
                fg_color=BG_CARD_ALT,
                button_color=BLURPLE,
                command=self._on_settings_preset_changed,
            ),
        )
        self._add_option_row(
            c_perf,
            2,
            self._t("lbl_ocr_threads"),
            ctk.CTkOptionMenu(
                c_perf,
                values=["1", "2", "3", "4"],
                variable=self._s_ocr_threads,
                fg_color=BG_CARD_ALT,
                button_color=BLURPLE,
            ),
        )
        self._add_switch_row(c_perf, 3, self._t("lbl_low_priority"), self._s_low_priority)
        self._add_entry_row(c_perf, 4, self._t("lbl_in_match_interval"), self._s_in_match_interval)
        self._add_entry_row(c_perf, 5, self._t("lbl_idle_interval"), self._s_idle_interval)

        # Card 2: App, Language & Windows Behavior
        c_app = self._make_section_card(scroll, 1, self._t("sec_app"))
        self._s_language = ctk.StringVar()
        self._s_start_windows = ctk.BooleanVar()
        self._s_start_minimized = ctk.BooleanVar()
        self._s_check_updates = ctk.BooleanVar()
        self._s_auto_start = ctk.BooleanVar()

        self._add_option_row(
            c_app,
            1,
            self._t("lbl_language"),
            ctk.CTkOptionMenu(
                c_app,
                values=list(LANGUAGE_LABELS.values()),
                variable=self._s_language,
                fg_color=BG_CARD_ALT,
                button_color=BLURPLE,
            ),
        )
        self._add_switch_row(c_app, 2, self._t("lbl_start_windows"), self._s_start_windows)
        self._add_switch_row(c_app, 3, self._t("lbl_start_minimized"), self._s_start_minimized)
        self._add_switch_row(c_app, 4, self._t("lbl_check_updates"), self._s_check_updates)
        self._add_switch_row(c_app, 5, self._t("lbl_auto_start"), self._s_auto_start)

        # Card 3: ADB & Wi-Fi
        c1 = self._make_section_card(scroll, 2, self._t("sec_adb"))
        self._s_conn_mode = ctk.StringVar()
        self._s_phone_ip = ctk.StringVar()
        self._s_phone_port = ctk.StringVar()
        self._s_adb_path = ctk.StringVar()
        self._s_check_interval = ctk.StringVar()
        self._s_grace_sec = ctk.StringVar()
        self._s_auto_detect = ctk.BooleanVar()

        self._add_option_row(
            c1,
            1,
            self._t("lbl_conn_mode"),
            ctk.CTkOptionMenu(
                c1,
                values=["auto", "wifi", "usb"],
                variable=self._s_conn_mode,
                fg_color=BG_CARD_ALT,
                button_color=BLURPLE,
            ),
        )
        self._add_entry_row(c1, 2, self._t("lbl_phone_ip"), self._s_phone_ip)
        self._add_entry_row(c1, 3, self._t("lbl_phone_port"), self._s_phone_port)
        self._add_browse_row(c1, 4, self._t("lbl_adb_path"), self._s_adb_path, [("ADB executable", "adb.exe"), ("All", "*.*")])
        self._add_entry_row(c1, 5, self._t("lbl_check_interval"), self._s_check_interval)
        self._add_entry_row(c1, 6, self._t("lbl_grace_sec"), self._s_grace_sec)
        self._add_switch_row(c1, 7, self._t("lbl_auto_detect"), self._s_auto_detect)

        # Card 4: Vision & scrcpy
        c2 = self._make_section_card(scroll, 3, self._t("sec_vision"))
        self._s_vis_enabled = ctk.BooleanVar()
        self._s_vis_interval = ctk.StringVar()
        self._s_scrcpy_mode = ctk.StringVar()
        self._s_scrcpy_auto = ctk.BooleanVar()
        self._s_scrcpy_hidden = ctk.BooleanVar()
        self._s_scrcpy_fps = ctk.StringVar()
        self._s_scrcpy_size = ctk.StringVar()
        self._s_scrcpy_path = ctk.StringVar()

        self._add_switch_row(c2, 1, self._t("lbl_vis_enabled"), self._s_vis_enabled)
        self._add_entry_row(c2, 2, self._t("lbl_vis_interval"), self._s_vis_interval)
        self._add_option_row(
            c2,
            3,
            self._t("lbl_capture_source"),
            ctk.CTkOptionMenu(
                c2,
                values=["auto", "scrcpy", "adb"],
                variable=self._s_scrcpy_mode,
                fg_color=BG_CARD_ALT,
                button_color=BLURPLE,
            ),
        )
        self._add_switch_row(c2, 4, self._t("lbl_scrcpy_auto"), self._s_scrcpy_auto)
        self._add_switch_row(c2, 5, self._t("lbl_scrcpy_hidden"), self._s_scrcpy_hidden)
        self._add_option_row(
            c2,
            6,
            self._t("lbl_scrcpy_fps"),
            ctk.CTkOptionMenu(
                c2,
                values=["1", "2", "5"],
                variable=self._s_scrcpy_fps,
                fg_color=BG_CARD_ALT,
                button_color=BLURPLE,
            ),
        )
        self._add_option_row(
            c2,
            7,
            self._t("lbl_scrcpy_size"),
            ctk.CTkOptionMenu(
                c2,
                values=["800", "960", "1024"],
                variable=self._s_scrcpy_size,
                fg_color=BG_CARD_ALT,
                button_color=BLURPLE,
            ),
        )
        self._add_browse_row(
            c2, 8, self._t("lbl_scrcpy_path"), self._s_scrcpy_path, [("scrcpy executable", "scrcpy.exe"), ("All", "*.*")]
        )

        # Card 5: Discord Display
        c3 = self._make_section_card(scroll, 4, self._t("sec_display"))
        self._s_client_id = ctk.StringVar()
        self._s_display_type = ctk.StringVar()
        self._s_show_dev = ctk.BooleanVar()
        self._s_show_bat = ctk.BooleanVar()
        self._s_reset_match = ctk.BooleanVar()

        self._add_entry_row(c3, 1, self._t("lbl_client_id"), self._s_client_id)
        self._add_option_row(
            c3,
            2,
            self._t("lbl_display_type"),
            ctk.CTkOptionMenu(
                c3,
                values=["details", "name", "state"],
                variable=self._s_display_type,
                fg_color=BG_CARD_ALT,
                button_color=BLURPLE,
            ),
        )
        self._add_switch_row(c3, 3, self._t("lbl_show_dev"), self._s_show_dev)
        self._add_switch_row(c3, 4, self._t("lbl_show_bat"), self._s_show_bat)
        self._add_switch_row(c3, 5, self._t("lbl_reset_match"), self._s_reset_match)

        footer = ctk.CTkFrame(page, fg_color="transparent")
        footer.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        ctk.CTkButton(
            footer,
            text=self._t("btn_reset_defaults"),
            height=40,
            corner_radius=10,
            fg_color=BG_CARD_ALT,
            hover_color=BORDER,
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=self._reset_defaults_clicked,
        ).pack(side="left")
        ctk.CTkButton(
            footer,
            text=self._t("btn_save_apply"),
            height=40,
            corner_radius=10,
            fg_color=BLURPLE,
            hover_color=BLURPLE_HOVER,
            font=ctk.CTkFont("Segoe UI", 13, "bold"),
            command=self._save_settings_clicked,
        ).pack(side="right")
        return page

    # ------------------------------------------------------- Updates & App Tab
    def _build_updates_page(self, parent: ctk.CTkFrame) -> ctk.CTkFrame:
        page = ctk.CTkFrame(parent, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        ctk.CTkLabel(
            header,
            text=self._t("upd_title"),
            font=ctk.CTkFont("Segoe UI", 20, "bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        ctk.CTkLabel(
            header,
            text=f"  v{APP_VERSION}  ",
            corner_radius=8,
            fg_color=BG_CARD,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            height=28,
        ).pack(side="right")

        scroll = ctk.CTkScrollableFrame(page, fg_color="transparent")
        scroll.grid(row=1, column=0, sticky="nsew")
        scroll.grid_columnconfigure(0, weight=1)

        # Card 1: Auto Update
        u_card = self._make_section_card(scroll, 0, self._t("sec_auto_update"))
        u_card.grid_columnconfigure(0, weight=1)

        self._upd_status_lbl = ctk.CTkLabel(
            u_card,
            text=self._t("upd_current_repo", version=APP_VERSION, repo=GITHUB_REPO),
            font=ctk.CTkFont("Segoe UI", 13),
            text_color=TEXT_MUTED,
            anchor="w",
            wraplength=650,
            justify="left",
        )
        self._upd_status_lbl.grid(row=1, column=0, columnspan=3, sticky="ew", padx=16, pady=(2, 8))

        self._upd_progress = ctk.CTkProgressBar(u_card, progress_color=BLURPLE, fg_color=BG_DARKEST)
        self._upd_progress.grid(row=2, column=0, columnspan=3, sticky="ew", padx=16, pady=(0, 10))
        self._upd_progress.set(0)

        upd_btns = ctk.CTkFrame(u_card, fg_color="transparent")
        upd_btns.grid(row=3, column=0, columnspan=3, sticky="ew", padx=16, pady=(0, 10))

        self._btn_check_upd = ctk.CTkButton(
            upd_btns,
            text=self._t("btn_check_updates"),
            height=36,
            corner_radius=8,
            fg_color=BLURPLE,
            hover_color=BLURPLE_HOVER,
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=lambda: self._check_updates_async(silent_if_latest=False),
        )
        self._btn_check_upd.pack(side="left", padx=(0, 8))

        self._btn_apply_upd = ctk.CTkButton(
            upd_btns,
            text=self._t("btn_download_install"),
            height=36,
            corner_radius=8,
            fg_color=GREEN,
            hover_color=GREEN_HOVER,
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            state="disabled",
            command=self._download_and_apply_update,
        )
        self._btn_apply_upd.pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            upd_btns,
            text=self._t("btn_open_releases"),
            height=36,
            corner_radius=8,
            fg_color=BG_CARD_ALT,
            hover_color=BORDER,
            font=ctk.CTkFont("Segoe UI", 12),
            command=lambda: webbrowser.open(
                self._latest_update_info.release_url
                if self._latest_update_info
                else f"https://github.com/{GITHUB_REPO}/releases"
            ),
        ).pack(side="left")

        self._upd_notes_box = ctk.CTkTextbox(
            u_card,
            height=115,
            fg_color=BG_DARKEST,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont("Segoe UI", 12),
            corner_radius=8,
            border_width=0,
        )
        self._upd_notes_box.grid(row=4, column=0, columnspan=3, sticky="ew", padx=16, pady=(0, 10))
        self._upd_notes_box.insert("1.0", self._t("upd_notes_placeholder"))
        self._upd_notes_box.configure(state="disabled")

        tok_row = ctk.CTkFrame(u_card, fg_color="transparent")
        tok_row.grid(row=5, column=0, columnspan=3, sticky="ew", padx=16, pady=(0, 14))
        tok_row.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            tok_row,
            text=self._t("lbl_github_token"),
            font=ctk.CTkFont("Segoe UI", 11),
            text_color=TEXT_SUBTLE,
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._s_github_token = ctk.StringVar()
        ctk.CTkEntry(
            tok_row,
            textvariable=self._s_github_token,
            show="•",
            fg_color=BG_DARKEST,
            border_color=BORDER,
        ).grid(row=1, column=0, columnspan=2, sticky="ew", padx=(0, 8))
        ctk.CTkButton(
            tok_row,
            text=self._t("btn_save_token"),
            width=96,
            fg_color=BG_CARD_ALT,
            hover_color=BORDER,
            command=self._save_github_token,
        ).grid(row=1, column=2)

        # Card 2: Windows Installation & Shortcuts
        w_card = self._make_section_card(scroll, 1, self._t("sec_windows_install"))
        w_card.grid_columnconfigure(0, weight=1)

        self._install_status_lbl = ctk.CTkLabel(
            w_card,
            text="",
            font=ctk.CTkFont("Segoe UI", 12),
            text_color=TEXT_MUTED,
            anchor="w",
            wraplength=650,
            justify="left",
        )
        self._install_status_lbl.grid(row=1, column=0, columnspan=3, sticky="ew", padx=16, pady=(2, 10))

        w_btns = ctk.CTkFrame(w_card, fg_color="transparent")
        w_btns.grid(row=2, column=0, columnspan=3, sticky="ew", padx=16, pady=(0, 14))

        ctk.CTkButton(
            w_btns,
            text=self._t("btn_install_win"),
            height=36,
            corner_radius=8,
            fg_color=BLURPLE,
            hover_color=BLURPLE_HOVER,
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=self._install_windows_clicked,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            w_btns,
            text=self._t("btn_desktop_shortcut"),
            height=36,
            corner_radius=8,
            fg_color=BG_CARD_ALT,
            hover_color=BORDER,
            font=ctk.CTkFont("Segoe UI", 12),
            command=self._create_desktop_shortcut_clicked,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            w_btns,
            text=self._t("btn_open_config_dir"),
            height=36,
            corner_radius=8,
            fg_color=BG_CARD_ALT,
            hover_color=BORDER,
            font=ctk.CTkFont("Segoe UI", 12),
            command=lambda: open_folder_in_explorer(BASE_DIR),
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            w_btns,
            text=self._t("btn_uninstall"),
            height=36,
            corner_radius=8,
            fg_color="#472326",
            hover_color=RED_HOVER,
            text_color="#FF9B9E",
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=self._uninstall_windows_clicked,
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
        ctk.CTkLabel(card, text=label, text_color=TEXT_MUTED, anchor="w").grid(
            row=row, column=0, padx=(16, 12), pady=6, sticky="w"
        )
        ctk.CTkEntry(card, textvariable=var, fg_color=BG_DARKEST, border_color=BORDER).grid(
            row=row, column=1, columnspan=2, padx=(0, 16), pady=6, sticky="ew"
        )

    def _add_option_row(self, card: ctk.CTkFrame, row: int, label: str, widget: ctk.CTkBaseClass) -> None:
        ctk.CTkLabel(card, text=label, text_color=TEXT_MUTED, anchor="w").grid(
            row=row, column=0, padx=(16, 12), pady=6, sticky="w"
        )
        widget.grid(row=row, column=1, padx=(0, 16), pady=6, sticky="w")

    def _add_switch_row(self, card: ctk.CTkFrame, row: int, label: str, var: ctk.BooleanVar) -> None:
        ctk.CTkLabel(card, text=label, text_color=TEXT_MUTED, anchor="w").grid(
            row=row, column=0, padx=(16, 12), pady=6, sticky="w"
        )
        ctk.CTkSwitch(card, text="", variable=var, progress_color=BLURPLE).grid(
            row=row, column=1, padx=(0, 16), pady=6, sticky="w"
        )

    def _add_browse_row(
        self,
        card: ctk.CTkFrame,
        row: int,
        label: str,
        var: ctk.StringVar,
        filetypes: list[tuple[str, str]],
    ) -> None:
        ctk.CTkLabel(card, text=label, text_color=TEXT_MUTED, anchor="w").grid(
            row=row, column=0, padx=(16, 12), pady=6, sticky="w"
        )
        ctk.CTkEntry(card, textvariable=var, fg_color=BG_DARKEST, border_color=BORDER).grid(
            row=row, column=1, padx=(0, 8), pady=6, sticky="ew"
        )
        ctk.CTkButton(
            card,
            text=self._t("btn_browse"),
            width=80,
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
            text=self._t("logs_title"),
            font=ctk.CTkFont("Segoe UI", 20, "bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        ctk.CTkButton(
            top,
            text=self._t("btn_clear_logs"),
            width=100,
            height=32,
            fg_color=BG_CARD_ALT,
            hover_color=BORDER,
            command=self._clear_logs,
        ).pack(side="right")

        ctk.CTkButton(
            top,
            text=self._t("btn_copy_logs"),
            width=100,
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
        preset_label = preset_key_to_label(c.performance.preset, self._lang)
        self._s_perf_preset.set(preset_label)
        self._s_ocr_threads.set(str(c.performance.ocr_threads))
        self._s_low_priority.set(c.performance.low_priority_process)
        self._s_in_match_interval.set(str(c.performance.in_match_vision_interval_sec))
        self._s_idle_interval.set(str(c.performance.idle_check_interval_sec))

        self._s_language.set(language_to_label(c.language))
        self._sb_lang_seg.set(language_to_label(c.language))
        self._s_start_windows.set(is_startup_enabled() or c.start_with_windows)
        self._s_start_minimized.set(c.start_minimized)
        self._s_check_updates.set(c.updates.check_on_startup)
        self._s_auto_start.set(c.auto_start_rpc)
        self._s_github_token.set(c.updates.github_token)

        self._s_conn_mode.set(c.connection_mode)
        self._s_phone_ip.set(c.phone_ip)
        self._s_phone_port.set(str(c.phone_port))
        self._s_adb_path.set(c.adb_path)
        self._s_check_interval.set(str(c.check_interval_sec))
        self._s_grace_sec.set(str(c.grace_period_sec))
        self._s_auto_detect.set(c.auto_detect_games)

        self._s_vis_enabled.set(c.vision.enabled)
        self._s_vis_interval.set(str(c.vision.interval_sec))
        self._s_scrcpy_mode.set(c.vision.scrcpy.mode)
        self._s_scrcpy_auto.set(c.vision.scrcpy.auto_launch)
        self._s_scrcpy_hidden.set(c.vision.scrcpy.hidden)
        self._s_scrcpy_fps.set(str(c.vision.scrcpy.max_fps))
        self._s_scrcpy_size.set(str(c.vision.scrcpy.max_size))
        self._s_scrcpy_path.set(c.vision.scrcpy.path)

        self._s_client_id.set(c.client_id)
        self._s_display_type.set(c.display.status_display_type)
        self._s_show_dev.set(c.display.show_device_info)
        self._s_show_bat.set(c.display.show_battery)
        self._s_reset_match.set(c.display.reset_timer_on_match)

        self._quick_vision_var.set(c.vision.enabled)
        self._quick_hidden_var.set(c.vision.scrcpy.hidden)
        self._quick_reset_var.set(c.display.reset_timer_on_match)
        self._quick_preset_var.set(preset_label)
        self._sync_preview_device_visibility()

    def _on_settings_preset_changed(self, chosen_label: str) -> None:
        key = preset_label_to_key(chosen_label)
        preset = PERFORMANCE_PRESETS.get(key)
        if not preset:
            return
        self._s_ocr_threads.set(str(preset["ocr_threads"]))
        self._s_low_priority.set(bool(preset["low_priority_process"]))
        self._s_in_match_interval.set(str(preset["in_match_vision_interval_sec"]))
        self._s_idle_interval.set(str(preset["idle_check_interval_sec"]))
        self._s_check_interval.set(str(preset["check_interval_sec"]))
        self._s_vis_interval.set(str(preset["vision_interval_sec"]))
        self._s_scrcpy_fps.set(str(preset["scrcpy_max_fps"]))
        self._s_scrcpy_size.set(str(preset["scrcpy_max_size"]))

    def _on_quick_preset_selected(self, chosen_label: str) -> None:
        key = preset_label_to_key(chosen_label)
        apply_performance_preset(self.config_obj, key)
        set_process_low_priority(self.config_obj.performance.low_priority_process)
        save_config(self.config_obj, self.config_path)
        self._load_settings_into_form()
        self._emit_log(
            f"[Performance] Switched preset to {chosen_label} ({self.config_obj.performance.ocr_threads} OCR threads)"
        )
        self._restart_if_running()

    def _apply_quick_toggles(self) -> None:
        self.config_obj.vision.enabled = self._quick_vision_var.get()
        self.config_obj.vision.scrcpy.hidden = self._quick_hidden_var.get()
        self.config_obj.display.reset_timer_on_match = self._quick_reset_var.get()
        save_config(self.config_obj, self.config_path)
        self._load_settings_into_form()
        self._restart_if_running()

    def _reset_defaults_clicked(self) -> None:
        fresh = AppConfig()
        fresh.language = self._lang
        fresh.client_id = self.config_obj.client_id or DEFAULT_CLIENT_ID
        fresh.updates.github_token = self.config_obj.updates.github_token
        self.config_obj = fresh
        self._load_settings_into_form()
        self._settings_toast.configure(text=self._t("toast_defaults_loaded"), text_color=YELLOW)
        self.after(3500, lambda: self._settings_toast.configure(text=""))

    def _save_settings_clicked(self) -> None:
        try:
            c = self.config_obj
            new_lang = normalize_language(self._s_language.get())
            lang_changed = new_lang != self._lang
            c.language = new_lang

            c.performance.preset = preset_label_to_key(self._s_perf_preset.get())
            c.performance.ocr_threads = max(1, min(4, int(self._s_ocr_threads.get().strip() or "2")))
            c.performance.low_priority_process = self._s_low_priority.get()
            c.performance.in_match_vision_interval_sec = max(
                1.5, float(self._s_in_match_interval.get().strip() or "6.0")
            )
            c.performance.idle_check_interval_sec = max(1.5, float(self._s_idle_interval.get().strip() or "4.0"))

            c.start_with_windows = self._s_start_windows.get()
            c.start_minimized = self._s_start_minimized.get()
            c.updates.check_on_startup = self._s_check_updates.get()
            c.auto_start_rpc = self._s_auto_start.get()

            c.connection_mode = self._s_conn_mode.get().strip() or "auto"
            c.phone_ip = self._s_phone_ip.get().strip()
            c.phone_port = max(1, int(float(self._s_phone_port.get().strip() or "5555")))
            c.adb_path = self._s_adb_path.get().strip()
            c.check_interval_sec = max(0.8, float(self._s_check_interval.get().strip() or "2.0"))
            c.grace_period_sec = max(5.0, float(self._s_grace_sec.get().strip() or "45"))
            c.auto_detect_games = self._s_auto_detect.get()

            c.vision.enabled = self._s_vis_enabled.get()
            c.vision.interval_sec = max(0.8, float(self._s_vis_interval.get().strip() or "2.5"))
            c.vision.scrcpy.mode = self._s_scrcpy_mode.get().strip() or "auto"
            c.vision.scrcpy.auto_launch = self._s_scrcpy_auto.get()
            c.vision.scrcpy.hidden = self._s_scrcpy_hidden.get()
            c.vision.scrcpy.max_fps = max(1, int(self._s_scrcpy_fps.get().strip() or "1"))
            c.vision.scrcpy.max_size = max(480, int(self._s_scrcpy_size.get().strip() or "960"))
            c.vision.scrcpy.bitrate = "1M" if c.vision.scrcpy.max_fps <= 1 else "2M"
            c.vision.scrcpy.path = self._s_scrcpy_path.get().strip()

            c.client_id = self._s_client_id.get().strip() or DEFAULT_CLIENT_ID
            c.display.status_display_type = self._s_display_type.get().strip() or "details"
            c.display.show_device_info = self._s_show_dev.get()
            c.display.show_battery = self._s_show_bat.get()
            c.display.reset_timer_on_match = self._s_reset_match.get()

            set_process_low_priority(c.performance.low_priority_process)
            ok_start, start_msg = set_startup_enabled(c.start_with_windows, minimized=c.start_minimized)
            if not ok_start:
                self._emit_log(f"[!] {start_msg}")

            saved_to = save_config(c, self.config_path)
            if lang_changed:
                self._restart_if_running()
                self.after(10, lambda nl=new_lang, fname=saved_to.name: self._finish_lang_save(nl, fname))
            else:
                self._load_settings_into_form()
                self._apply_live_state(self._latest_state)
                self._settings_toast.configure(text=self._t("toast_saved", filename=saved_to.name), text_color=GREEN)
                self.after(3000, lambda: self._settings_toast.configure(text=""))
                self._restart_if_running()
        except ValueError as exc:
            self._settings_toast.configure(text=self._t("toast_invalid_num", err=exc), text_color=RED)

    def _finish_lang_save(self, new_lang: str, filename: str) -> None:
        self._apply_language_change(new_lang, save_and_restart=False)
        self._settings_toast.configure(text=self._t("toast_saved", filename=filename), text_color=GREEN)
        self.after(3000, lambda: self._settings_toast.configure(text=""))

    def _save_github_token(self) -> None:
        self.config_obj.updates.github_token = self._s_github_token.get().strip()
        save_config(self.config_obj, self.config_path)
        self._upd_status_lbl.configure(text=self._t("toast_token_saved"), text_color=GREEN)

    def _restart_if_running(self) -> None:
        if self._running:
            self.stop_rpc()
            self.after(250, self.start_rpc)

    # ------------------------------------------------------- Updates & Install
    def _refresh_install_status_ui(self) -> None:
        installed = is_installed_in_windows()
        install_dir = get_install_dir()
        if installed:
            txt = self._t("install_status_installed", install_dir=install_dir)
            color = GREEN
        else:
            txt = self._t("install_status_portable", base_dir=BASE_DIR)
            color = TEXT_MUTED
        self._install_status_lbl.configure(text=txt, text_color=color)

    def _install_windows_clicked(self) -> None:
        ok, msg, _ = install_to_windows(
            create_desktop_shortcut=True,
            enable_startup=self.config_obj.start_with_windows,
            start_minimized=self.config_obj.start_minimized,
        )
        self._emit_log(f"[Windows] {msg}")
        self._refresh_install_status_ui()
        self._install_status_lbl.configure(text=msg, text_color=GREEN if ok else RED)

    def _create_desktop_shortcut_clicked(self) -> None:
        if getattr(sys, "frozen", False):
            target = Path(sys.executable).resolve()
        else:
            dist_exe = BASE_DIR / "dist" / EXE_ASSET_NAME
            target = dist_exe if dist_exe.is_file() else Path(sys.executable).resolve()
        ico = ensure_ico_file()
        ok = create_windows_shortcut(target, get_desktop_shortcut_path(), icon_path=ico, working_dir=target.parent)
        msg = self._t("shortcut_created") if ok else self._t("shortcut_failed")
        self._emit_log(f"[Windows] {msg}")
        self._install_status_lbl.configure(text=msg, text_color=GREEN if ok else RED)

    def _uninstall_windows_clicked(self) -> None:
        ok, msg = uninstall_from_windows()
        self.config_obj.start_with_windows = False
        save_config(self.config_obj, self.config_path)
        self._load_settings_into_form()
        self._emit_log(f"[Windows] {msg}")
        self._refresh_install_status_ui()
        self._install_status_lbl.configure(text=msg, text_color=YELLOW if ok else RED)

    def _check_updates_async(self, silent_if_latest: bool = False) -> None:
        if self._updating_now:
            return
        if not silent_if_latest:
            self._upd_status_lbl.configure(text=self._t("upd_checking"), text_color=TEXT_MUTED)
            self._btn_check_upd.configure(state="disabled")

        token = self.config_obj.updates.github_token

        def _worker() -> None:
            info = check_for_updates(github_token=token)
            self._events.put(("update_checked", (info, silent_if_latest)))

        threading.Thread(target=_worker, daemon=True).start()

    def _handle_update_checked(self, info: UpdateInfo, silent_if_latest: bool) -> None:
        self._latest_update_info = info
        self._btn_check_upd.configure(state="normal")
        if info.error:
            if not silent_if_latest:
                self._upd_status_lbl.configure(text=info.error, text_color=YELLOW)
                self._set_textbox_text(self._upd_notes_box, info.error)
            return

        if info.is_update_available:
            size_str = f" ({_format_mb(info.asset_size)})" if info.asset_size else ""
            msg = self._t("upd_available", latest=info.latest_version, size=size_str, current=info.current_version)
            self._upd_status_lbl.configure(text=msg, text_color=GREEN)
            self._btn_apply_upd.configure(state="normal" if info.asset_name else "disabled")
            self._set_textbox_text(
                self._upd_notes_box,
                info.notes or self._t("upd_ready_notes", latest=info.latest_version),
            )
            self._update_banner_lbl.configure(text=f"★ {msg}")
            self._update_banner.grid(row=1, column=0, sticky="ew", pady=(0, 12))
            self._nav_buttons["updates"].configure(text=f"  {self._t('nav_updates')}  ●")
            if not silent_if_latest:
                self._emit_log(f"[Update] {msg}")
        else:
            self._btn_apply_upd.configure(state="disabled")
            self._update_banner.grid_forget()
            self._nav_buttons["updates"].configure(text=f"  {self._t('nav_updates')}")
            if not silent_if_latest:
                self._upd_status_lbl.configure(
                    text=self._t("upd_up_to_date", current=info.current_version, auth=info.auth_source),
                    text_color=GREEN,
                )
                self._set_textbox_text(
                    self._upd_notes_box,
                    info.notes or self._t("upd_latest_notes", tag=info.tag_name),
                )

    def _download_and_apply_update(self) -> None:
        info = self._latest_update_info
        if self._updating_now or info is None or not info.is_update_available:
            return
        if not getattr(sys, "frozen", False):
            webbrowser.open(info.release_url)
            self._upd_status_lbl.configure(text=self._t("upd_source_opened"), text_color=YELLOW)
            return

        self._updating_now = True
        self._btn_check_upd.configure(state="disabled")
        self._btn_apply_upd.configure(state="disabled")
        self._upd_progress.set(0)
        self._upd_status_lbl.configure(text=self._t("upd_downloading", latest=info.latest_version), text_color=BLURPLE)

        current_exe = Path(sys.executable).resolve()
        new_exe = current_exe.with_name(f"{current_exe.stem}.new.exe")
        token = self.config_obj.updates.github_token

        def _worker() -> None:
            try:
                last_pct = -1

                def _on_prog(done: int, total: int) -> None:
                    nonlocal last_pct
                    pct = int(done * 100 / total) if total > 0 else 0
                    if pct != last_pct and (pct % 2 == 0 or pct >= 100):
                        last_pct = pct
                        self._events.put(("update_progress", (done, total)))

                download_update_asset(info, new_exe, github_token=token, on_progress=_on_prog)
                self._events.put(("update_ready", (new_exe, current_exe)))
            except Exception as exc:
                self._events.put(("update_error", str(exc)))

        threading.Thread(target=_worker, daemon=True).start()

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
        self._sync_running_state_ui()
        self._worker_thread = threading.Thread(target=self._run_worker, daemon=True)
        self._worker_thread.start()

    def stop_rpc(self) -> None:
        if not self._running:
            return
        self._running = False
        self._stop_event.set()
        self._sync_running_state_ui()
        self._emit_log("[*] Stopped Discord RPC.")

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
        set_process_low_priority(config.performance.low_priority_process)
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
                mode=config.vision.scrcpy.mode,
                scrcpy_path=config.vision.scrcpy.path,
                window_title=config.vision.scrcpy.window_title,
                auto_launch=config.vision.scrcpy.auto_launch,
                hidden=config.vision.scrcpy.hidden,
                max_size=config.vision.scrcpy.max_size,
                max_fps=config.vision.scrcpy.max_fps,
                bitrate=config.vision.scrcpy.bitrate,
                low_priority=config.performance.low_priority_process,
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

            self._emit_log(
                f"[*] Started RPC (lang={config.language}, mode={config.connection_mode}, "
                f"CPU={config.performance.preset}, {config.performance.ocr_threads} OCR threads, "
                f"scrcpy {config.vision.scrcpy.max_fps}fps)"
            )
            if presence.connect():
                self._emit_log("[+] Connected to Discord Desktop IPC!")
            else:
                self._emit_log("[!] Waiting for Discord Desktop (will auto-reconnect).")

            while not self._stop_event.is_set():
                controller.tick()
                self._stop_event.wait(controller.recommended_sleep_sec)
        except Exception as exc:
            self._emit_log(f"[!] Worker error: {exc}")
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
                    self._emit_log("[!] scrcpy.exe not found. Please configure its path in Settings.")
                    return
                adb = AdbClient(
                    adb_path=self.config_obj.adb_path,
                    connection_mode=self.config_obj.connection_mode,
                    phone_ip=self.config_obj.phone_ip,
                    phone_port=self.config_obj.phone_port,
                )
                serial = adb.ensure_connected()
                if not serial:
                    self._emit_log("[!] No ADB device connected to launch scrcpy.")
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
                    self._emit_log(f"[+] Opened scrcpy window for {serial}")
            except Exception as exc:
                self._emit_log(f"[!] Failed to open scrcpy: {exc}")

        threading.Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------- Games List
    def _refresh_games_list_async(self) -> None:
        def _worker() -> None:
            from core.adb_client import AdbClient
            from core.metadata_resolver import MetadataResolver

            rows: list[dict[str, Any]] = []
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
                    effective_det = "pubg_mobile" if meta.detector.lower() == "pubg_mobile" else "generic"
                    rows.append(
                        {
                            "package": pkg,
                            "name": meta.name,
                            "detector": effective_det,
                            "on_device": pkg in detected,
                            "icon_url": meta.icon_url,
                        }
                    )
            except Exception as exc:
                self._emit_log(f"[!] Failed to scan games list: {exc}")
            self._events.put(("games_list", rows))

        threading.Thread(target=_worker, daemon=True).start()

    def _render_games_cards(self) -> None:
        for child in self._games_scroll.winfo_children():
            child.destroy()

        query = self._game_search_entry.get().strip().lower()
        filtered = [
            row
            for row in self._cached_games_rows
            if not query or query in str(row["name"]).lower() or query in str(row["package"]).lower()
        ]
        if not filtered:
            ctk.CTkLabel(
                self._games_scroll,
                text=self._t("games_empty"),
                text_color=TEXT_SUBTLE,
            ).grid(row=0, column=0, pady=24, padx=16)
            return

        detector_colors = {
            "pubg_mobile": "#E09F3E",
            "generic": BG_CARD_ALT,
        }
        fallback_small_icon = self._icon_cache.get("__fallback_small__")
        if fallback_small_icon is None:
            brand_small = create_brand_icon_image(80)
            fallback_small_icon = ctk.CTkImage(light_image=brand_small, dark_image=brand_small, size=(40, 40))
            self._icon_cache["__fallback_small__"] = fallback_small_icon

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

            icon_img = self._icon_cache.get(str(row["icon_url"])) or fallback_small_icon
            ctk.CTkLabel(card, image=icon_img, text="").grid(row=0, column=0, rowspan=2, padx=(12, 12), pady=10)
            ctk.CTkLabel(
                card,
                text=str(row["name"]),
                font=ctk.CTkFont("Segoe UI", 14, "bold"),
                text_color=TEXT_PRIMARY,
                anchor="w",
            ).grid(row=0, column=1, sticky="ew", pady=(10, 0))
            ctk.CTkLabel(
                card,
                text=str(row["package"]),
                font=ctk.CTkFont("Consolas", 11),
                text_color=TEXT_SUBTLE,
                anchor="w",
            ).grid(row=1, column=1, sticky="ew", pady=(0, 10))

            badge_text = (
                self._t("badge_pubg_vision") if row["detector"] == "pubg_mobile" else self._t("badge_playing_only")
            )
            badge_color = detector_colors.get(str(row["detector"]), BG_CARD_ALT)
            ctk.CTkLabel(
                card,
                text=badge_text,
                corner_radius=6,
                fg_color=badge_color,
                text_color="#FFFFFF",
                font=ctk.CTkFont("Segoe UI", 10, "bold"),
                height=22,
            ).grid(row=0, column=2, padx=(8, 12), pady=(10, 2), sticky="e")

            on_dev = bool(row.get("on_device"))
            src_text = self._t("src_on_device") if on_dev else "games.json"
            src_color = GREEN if on_dev else TEXT_SUBTLE
            ctk.CTkLabel(
                card,
                text=src_text,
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
                    self._latest_state = payload
                    if not self._in_tray:
                        self._apply_live_state(payload)
                elif kind == "games_list":
                    self._cached_games_rows = list(payload)
                    if not self._in_tray:
                        self._render_games_cards()
                    self._prefetch_row_icons(self._cached_games_rows)
                elif kind == "icon_ready":
                    url, ctk_img = payload
                    self._icon_cache[url] = ctk_img
                    if not self._in_tray:
                        if url == self._current_icon_url:
                            self._preview_icon_label.configure(image=ctk_img)
                        if self._active_tab == "games":
                            self._render_games_cards()
                elif kind == "worker_stopped":
                    self._running = False
                    if not self._in_tray:
                        self._sync_running_state_ui()
                elif kind == "update_checked":
                    info, silent = payload
                    self._handle_update_checked(info, silent)
                elif kind == "update_progress":
                    done, total = payload
                    ratio = (done / total) if total > 0 else 0.0
                    self._upd_progress.set(min(1.0, max(0.0, ratio)))
                    self._upd_status_lbl.configure(
                        text=self._t(
                            "upd_downloading_prog",
                            done=_format_mb(done),
                            total=_format_mb(total),
                            pct=int(ratio * 100),
                        ),
                        text_color=BLURPLE,
                    )
                elif kind == "update_ready":
                    new_exe, current_exe = payload
                    self._upd_progress.set(1.0)
                    self._upd_status_lbl.configure(text=self._t("upd_download_done"), text_color=GREEN)
                    if launch_self_update_helper(new_exe, current_exe):
                        self.after(300, self.quit_app)
                    else:
                        self._updating_now = False
                        self._btn_check_upd.configure(state="normal")
                        self._upd_status_lbl.configure(text=self._t("upd_helper_failed"), text_color=RED)
                elif kind == "update_error":
                    self._updating_now = False
                    self._btn_check_upd.configure(state="normal")
                    self._btn_apply_upd.configure(state="normal")
                    self._upd_status_lbl.configure(text=self._t("upd_error", err=payload), text_color=RED)
        except queue.Empty:
            pass
        if not self._quitting:
            delay_ms = 600 if self._in_tray else 250
            self.after(delay_ms, self._drain_events)

    def _prefetch_row_icons(self, rows: list[dict[str, Any]]) -> None:
        urls = [str(r["icon_url"]) for r in rows if r.get("icon_url") and str(r["icon_url"]) not in self._icon_cache]
        if not urls:
            return

        def _worker() -> None:
            for url in urls[:20]:
                pil_img = load_game_icon_image(url, size=80)
                ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(40, 40))
                self._events.put(("icon_ready", (url, ctk_img)))

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_live_state(self, st: dict[str, Any]) -> None:
        if not st:
            return
        adb_ok = bool(st.get("adb_connected"))
        model = st.get("device_model") or "Android"
        kind = st.get("connection_kind") or ""
        serial = st.get("serial") or ""
        battery = st.get("battery")

        if adb_ok:
            self._set_label(self._sb_adb_label, self._t("sb_phone_connected", model=model, kind=kind or "ADB"), GREEN)
            bat_str = self._t("sb_battery_serial", battery=battery, serial=serial) if battery is not None else serial
            self._set_label(self._sb_battery_label, bat_str)
            self._set_label(self._m_adb_val, self._t("metric_adb_connected", kind=kind or "ADB"), GREEN)
            self._set_label(self._m_adb_sub, f"{model} ({serial})" if serial else model)
        else:
            self._set_label(self._sb_adb_label, self._t("sb_phone_disconnected"), RED)
            self._set_label(self._sb_battery_label, st.get("error") or self._t("sb_enable_adb"))
            self._set_label(self._m_adb_val, self._t("metric_adb_disconnected"), RED)
            self._set_label(self._m_adb_sub, self._t("metric_adb_waiting"))

        if st.get("discord_connected"):
            self._set_label(self._sb_discord_label, self._t("sb_discord_connected"), GREEN)
        else:
            self._set_label(self._sb_discord_label, self._t("sb_discord_waiting"), YELLOW)

        preset_lbl = preset_key_to_label(
            st.get("perf_preset") or self.config_obj.performance.preset,
            self._lang,
        )
        src = st.get("capture_source") or ("adb" if self.config_obj.vision.enabled else "off")
        settled_tag = self._t("metric_perf_settled") if st.get("settled_in_match") else ""
        self._set_label(
            self._m_vis_val,
            f"{preset_lbl} ({self.config_obj.performance.ocr_threads}T)"
            if self.config_obj.vision.enabled
            else self._t("metric_perf_ocr_off"),
            TEXT_PRIMARY if self.config_obj.vision.enabled else TEXT_SUBTLE,
        )
        self._set_label(self._m_vis_sub, self._t("metric_perf_src", src=src, settled=settled_tag))

        fg = st.get("foreground_package") or self._t("metric_app_unknown")
        active_game = st.get("active_game") or ""
        detector = st.get("detector") or ""
        self._set_label(self._m_app_val, active_game or self._t("metric_app_not_in_game"), TEXT_PRIMARY)
        self._set_label(self._m_app_sub, f"{fg} ({detector})" if detector else fg)

        self._sync_preview_device_visibility()
        dev_parts: list[str] = []
        if self.config_obj.display.show_device_info and adb_ok and model:
            dev_parts.append(model)
        if self.config_obj.display.show_battery and adb_ok and battery is not None:
            dev_parts.append(f"{battery}%")

        if active_game:
            self._set_label(self._preview_title, active_game)
            self._set_label(
                self._preview_state,
                st.get("state") or translate_playing_state(self._lang),
                TEXT_PRIMARY,
            )
            if dev_parts:
                self._set_label(self._preview_device, self._t("rpc_device_prefix", text=" • ".join(dev_parts)))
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
            if self._current_icon_url:
                self._current_icon_url = ""
                self._preview_icon_label.configure(image=self._default_game_ctk)
            self._set_label(self._preview_title, self._t("rpc_waiting_title"))
            self._set_label(self._preview_state, self._t("rpc_waiting_state"), TEXT_MUTED)
            if dev_parts:
                self._set_label(self._preview_device, self._t("rpc_device_prefix", text=" • ".join(dev_parts)))
            else:
                self._set_label(self._preview_device, self._t("rpc_device_disconnected"))

    def _fetch_preview_icon(self, url: str) -> None:
        pil_img = load_game_icon_image(url, size=152)
        ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(76, 76))
        self._events.put(("icon_ready", (url, ctk_img)))

    def _update_preview_timer_once(self) -> None:
        start_ts = self._latest_state.get("session_start_ts") if self._running else None
        if start_ts is not None:
            self._set_label(self._preview_timer, self._t("rpc_elapsed", elapsed=_format_elapsed(start_ts)), GREEN)
        else:
            self._set_label(self._preview_timer, self._t("rpc_elapsed", elapsed="00:00"), TEXT_SUBTLE)

    def _refresh_timer_tick(self) -> None:
        if self._quitting:
            return
        if not self._in_tray:
            self._update_preview_timer_once()
        self.after(2000 if self._in_tray else 1000, self._refresh_timer_tick)

    def _append_log(self, msg: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{stamp}] {msg}"
        self._log_lines.append(line)
        trimmed = False
        if len(self._log_lines) > 500:
            self._log_lines = self._log_lines[-500:]
            trimmed = True
        self._recent_lines = self._log_lines[-8:]

        if not self._in_tray:
            self._append_textbox_line(self._log_box, line, rewrite_all=trimmed)
            self._set_textbox_text(self._recent_box, "\n".join(self._recent_lines))

    def _append_textbox_line(self, box: ctk.CTkTextbox, line: str, rewrite_all: bool = False) -> None:
        box.configure(state="normal")
        if rewrite_all:
            box.delete("1.0", "end")
            box.insert("1.0", "\n".join(self._log_lines))
        else:
            prefix = "\n" if box.index("end-1c") != "1.0" else ""
            box.insert("end", f"{prefix}{line}")
        box.see("end")
        box.configure(state="disabled")

    @staticmethod
    def _set_textbox_text(box: ctk.CTkTextbox, content: str) -> None:
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", content)
        box.see("end")
        box.configure(state="disabled")

    def _clear_logs(self) -> None:
        self._log_lines.clear()
        self._recent_lines.clear()
        self._set_textbox_text(self._log_box, "")
        self._set_textbox_text(self._recent_box, "")

    def _copy_logs(self) -> None:
        self.clipboard_clear()
        self.clipboard_append("\n".join(self._log_lines))

    # ------------------------------------------------------------ System Tray
    def _build_tray_menu(self) -> pystray.Menu:
        return pystray.Menu(
            pystray.MenuItem(self._t("tray_open"), lambda *_: self.after(0, self._show_from_tray), default=True),
            pystray.MenuItem(self._t("tray_toggle"), lambda *_: self.after(0, self.toggle_rpc)),
            pystray.MenuItem(
                self._t("tray_updates"),
                lambda *_: self.after(0, self._open_updates_from_tray),
            ),
            pystray.MenuItem(self._t("tray_quit"), lambda *_: self.after(0, self.quit_app)),
        )

    def _start_tray_icon(self) -> None:
        self._tray_icon = pystray.Icon(
            "DiscordRPCAndroid",
            create_brand_icon_image(64),
            f"{APP_NAME} v{APP_VERSION}",
            self._build_tray_menu(),
        )
        threading.Thread(target=self._tray_icon.run, daemon=True).start()

    def _refresh_tray_menu(self) -> None:
        if self._tray_icon is not None:
            try:
                self._tray_icon.menu = self._build_tray_menu()
                self._tray_icon.update_menu()
            except Exception:
                pass

    def _open_updates_from_tray(self) -> None:
        self._show_from_tray()
        self._switch_tab("updates")
        self._check_updates_async(silent_if_latest=False)

    def _hide_to_tray(self) -> None:
        self._in_tray = True
        self._emit_log("[GUI] Minimized to System Tray (ultra-low CPU idle mode).")
        self.withdraw()

    def _show_from_tray(self) -> None:
        self._in_tray = False
        self.deiconify()
        self.lift()
        self.focus_force()
        self._apply_live_state(self._latest_state)
        self._set_textbox_text(self._log_box, "\n".join(self._log_lines))
        self._set_textbox_text(self._recent_box, "\n".join(self._recent_lines))
        self._render_games_cards()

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


def launch_gui(config_path: Path | None = None, start_minimized: bool = False) -> int:
    app = DiscordRpcApp(config_path=config_path, start_minimized=start_minimized)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(launch_gui())
