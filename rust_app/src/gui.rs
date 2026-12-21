use crate::adb::AdbClient;
use crate::config::{
    apply_performance_preset, base_dir, load_config, save_config, AppConfig, GameRegistry,
};
use crate::i18n::{normalize_language, preset_key_to_label, tr};
use crate::metadata::MetadataResolver;
use crate::ocr::VisionEngine;
use crate::presence::PresenceManager;
use crate::screen_grabber::{
    find_scrcpy_executable, kill_any_managed_scrcpy, ScreenGrabber,
};
use crate::session::{RpcSessionController, SessionStatePayload};
use crate::updater::{
    check_for_updates, download_update_asset, launch_self_update_helper, UpdateInfo,
};
use crate::version::{APP_NAME, APP_VERSION, GITHUB_REPO};
use crate::windows_app::{
    create_windows_shortcut, get_desktop_shortcut_path, get_install_dir, install_to_windows,
    is_installed_in_windows, is_startup_enabled, load_embedded_icon_rgba, open_folder_in_explorer,
    set_process_low_priority, set_startup_enabled, uninstall_from_windows,
};
use eframe::egui::{
    self, Color32, FontData, FontDefinitions, FontFamily, RichText, Rounding, Stroke,
    TextureHandle, TextureOptions, Vec2, ViewportCommand,
};
use sha1_smol::Sha1;
use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::env;
use std::fs;
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicIsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tray_icon::menu::{Menu, MenuEvent, MenuItem};
use tray_icon::{Icon as TrayIconImage, TrayIcon, TrayIconBuilder, TrayIconEvent};
use windows_sys::Win32::Foundation::{BOOL, HWND, LPARAM, TRUE};
use windows_sys::Win32::System::Threading::GetCurrentProcessId;
use windows_sys::Win32::UI::WindowsAndMessaging::{
    DestroyWindow, EnumWindows, GetWindowTextLengthW, GetWindowTextW, GetWindowThreadProcessId,
    SW_HIDE, SW_RESTORE, SW_SHOW, SetForegroundWindow, ShowWindow,
};

const BG_DARKEST: Color32 = Color32::from_rgb(17, 18, 20);
const BG_SIDEBAR: Color32 = Color32::from_rgb(30, 31, 34);
const BG_MAIN: Color32 = Color32::from_rgb(35, 36, 40);
const BG_CARD: Color32 = Color32::from_rgb(43, 45, 49);
const BG_CARD_ALT: Color32 = Color32::from_rgb(49, 51, 56);
const BORDER: Color32 = Color32::from_rgb(63, 65, 71);
const BLURPLE: Color32 = Color32::from_rgb(88, 101, 242);
const GREEN: Color32 = Color32::from_rgb(35, 165, 90);
const YELLOW: Color32 = Color32::from_rgb(240, 178, 50);
const RED: Color32 = Color32::from_rgb(218, 55, 60);
const TEXT_PRIMARY: Color32 = Color32::from_rgb(242, 243, 245);
const TEXT_MUTED: Color32 = Color32::from_rgb(181, 186, 193);
const TEXT_SUBTLE: Color32 = Color32::from_rgb(148, 155, 164);

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Tab {
    Overview,
    Games,
    Settings,
    Updates,
    Logs,
}

#[derive(Debug, Clone)]
struct GameRow {
    package: String,
    name: String,
    detector: String,
    on_device: bool,
}

#[derive(Default)]
struct SharedWorkerState {
    running: bool,
    state: SessionStatePayload,
    logs: Vec<String>,
    games: Vec<GameRow>,
    update_info: Option<UpdateInfo>,
    update_status: String,
    download_progress: f32,
    downloading: bool,
    ready_update_exe: Option<PathBuf>,
}

impl SharedWorkerState {
    fn push_log(&mut self, msg: impl Into<String>) {
        let now_sec = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs();
        let local_sec = now_sec + 7 * 3600; // ICT UTC+7 display alignment
        let h = (local_sec / 3600) % 24;
        let m = (local_sec / 60) % 60;
        let s = local_sec % 60;
        let line = format!("[{:02}:{:02}:{:02}] {}", h, m, s, msg.into());
        self.logs.push(line);
        if self.logs.len() > 400 {
            let drain = self.logs.len() - 400;
            self.logs.drain(0..drain);
        }
    }
}

pub fn launch_gui(config_path: Option<PathBuf>, start_minimized: bool) -> i32 {
    let cfg = load_config(config_path.as_deref());
    set_process_low_priority(cfg.performance.low_priority_process);

    let (icon_rgba, iw, ih) = load_embedded_icon_rgba(64);
    let viewport = egui::ViewportBuilder::default()
        .with_title(format!("{} v{}", APP_NAME, APP_VERSION))
        .with_inner_size([1040.0, 700.0])
        .with_min_inner_size([880.0, 580.0])
        .with_visible(!start_minimized)
        .with_icon(Arc::new(egui::IconData {
            rgba: icon_rgba,
            width: iw,
            height: ih,
        }));

    let options = eframe::NativeOptions {
        viewport,
        ..Default::default()
    };

    let res = eframe::run_native(
        APP_NAME,
        options,
        Box::new(move |cc| {
            setup_vietnamese_fonts(&cc.egui_ctx);
            egui_extras::install_image_loaders(&cc.egui_ctx);
            Ok(Box::new(DiscordRpcGui::new(
                cc,
                config_path,
                cfg,
                start_minimized,
            )))
        }),
    );

    if res.is_ok() {
        0
    } else {
        1
    }
}

fn setup_vietnamese_fonts(ctx: &egui::Context) {
    let mut fonts = FontDefinitions::default();
    let win_fonts = PathBuf::from(r"C:\Windows\Fonts");
    for (name, file) in [("segoe_ui", "segoeui.ttf"), ("segoe_bold", "seguisb.ttf")] {
        let p = win_fonts.join(file);
        if let Ok(bytes) = fs::read(&p) {
            fonts
                .font_data
                .insert(name.into(), FontData::from_owned(bytes));
        }
    }
    if fonts.font_data.contains_key("segoe_ui") {
        if let Some(fam) = fonts.families.get_mut(&FontFamily::Proportional) {
            fam.insert(0, "segoe_ui".into());
        }
        if let Some(fam) = fonts.families.get_mut(&FontFamily::Monospace) {
            fam.push("segoe_ui".into());
        }
    }
    ctx.set_fonts(fonts);
}

struct TrayUiHolder {
    tray_icon: Option<TrayIcon>,
    item_open: MenuItem,
    item_toggle: MenuItem,
    item_quit: MenuItem,
}

thread_local! {
    static TRAY_UI_HOLDER: RefCell<Option<TrayUiHolder>> = const { RefCell::new(None) };
}

fn drop_tray_icon_now() {
    let _ = TRAY_UI_HOLDER.try_with(|cell| {
        if let Ok(mut guard) = cell.try_borrow_mut() {
            if let Some(mut holder) = guard.take() {
                drop(holder.tray_icon.take());
            }
        }
    });
}

fn refresh_tray_menu_labels(lang: &str) {
    let _ = TRAY_UI_HOLDER.try_with(|cell| {
        if let Ok(guard) = cell.try_borrow() {
            if let Some(holder) = guard.as_ref() {
                holder.item_open.set_text(tr(lang, "tray_open"));
                holder.item_toggle.set_text(tr(lang, "tray_toggle"));
                holder.item_quit.set_text(tr(lang, "tray_quit"));
            }
        }
    });
}

struct FindMainHwndCtx {
    pid: u32,
    found: HWND,
}

unsafe extern "system" fn find_own_main_hwnd_cb(hwnd: HWND, lparam: LPARAM) -> BOOL {
    let ctx = &mut *(lparam as *mut FindMainHwndCtx);
    let mut win_pid = 0u32;
    GetWindowThreadProcessId(hwnd, &mut win_pid);
    if win_pid != ctx.pid {
        return TRUE;
    }
    let len = GetWindowTextLengthW(hwnd);
    if len <= 0 {
        return TRUE;
    }
    let mut buf = vec![0u16; (len + 1) as usize];
    let copied = GetWindowTextW(hwnd, buf.as_mut_ptr(), len + 1);
    if copied > 0 {
        let title = String::from_utf16_lossy(&buf[..copied as usize]);
        if title.starts_with(APP_NAME) {
            ctx.found = hwnd;
            return 0;
        }
    }
    TRUE
}

fn resolve_main_hwnd(cache: &AtomicIsize) -> HWND {
    let cached = cache.load(Ordering::SeqCst);
    if cached != 0 {
        return cached as HWND;
    }
    let mut search = FindMainHwndCtx {
        pid: unsafe { GetCurrentProcessId() },
        found: std::ptr::null_mut(),
    };
    unsafe {
        EnumWindows(
            Some(find_own_main_hwnd_cb),
            &mut search as *mut _ as LPARAM,
        );
    }
    if !search.found.is_null() {
        cache.store(search.found as isize, Ordering::SeqCst);
    }
    search.found
}

fn hide_main_window(cache: &AtomicIsize, ctx: &egui::Context) {
    let hwnd = resolve_main_hwnd(cache);
    if !hwnd.is_null() {
        unsafe {
            ShowWindow(hwnd, SW_HIDE);
        }
    }
    ctx.send_viewport_cmd(ViewportCommand::Visible(false));
}

fn show_and_focus_main_window(cache: &AtomicIsize, ctx: &egui::Context) {
    let hwnd = resolve_main_hwnd(cache);
    if !hwnd.is_null() {
        unsafe {
            ShowWindow(hwnd, SW_SHOW);
            ShowWindow(hwnd, SW_RESTORE);
            SetForegroundWindow(hwnd);
        }
    }
    ctx.send_viewport_cmd(ViewportCommand::Visible(true));
    ctx.send_viewport_cmd(ViewportCommand::Minimized(false));
    ctx.send_viewport_cmd(ViewportCommand::Focus);
    ctx.request_repaint();
}

#[derive(Clone)]
struct RpcEngineControl {
    shared: Arc<Mutex<SharedWorkerState>>,
    stop_flag: Arc<AtomicBool>,
    worker_handle: Arc<Mutex<Option<std::thread::JoinHandle<()>>>>,
    live_config: Arc<Mutex<AppConfig>>,
}

impl RpcEngineControl {
    fn start(&self, ctx: &egui::Context) {
        if let Ok(mut slot) = self.worker_handle.lock() {
            if let Some(existing) = slot.as_ref() {
                if !existing.is_finished() {
                    return;
                }
            }
            let _ = slot.take();

            self.stop_flag.store(false, Ordering::SeqCst);
            let stop = Arc::clone(&self.stop_flag);
            let shared = Arc::clone(&self.shared);
            let cfg = self
                .live_config
                .lock()
                .map(|c| c.clone())
                .unwrap_or_default();
            let egui_ctx = ctx.clone();

            if let Ok(mut st) = shared.lock() {
                st.running = true;
                st.push_log(format!(
                    "[*] Started Rust RPC (lang={}, mode={}, cpu={}, {} OCR threads, scrcpy {}fps)",
                    cfg.language,
                    cfg.connection_mode,
                    cfg.performance.preset,
                    cfg.performance.ocr_threads,
                    cfg.vision.scrcpy.max_fps
                ));
            }

            *slot = Some(std::thread::spawn(move || {
                let adb = match AdbClient::new(
                    &cfg.adb_path,
                    &cfg.connection_mode,
                    &cfg.phone_ip,
                    cfg.phone_port,
                ) {
                    Ok(a) => a,
                    Err(e) => {
                        if let Ok(mut st) = shared.lock() {
                            st.running = false;
                            st.state.error = e.clone();
                            st.push_log(format!("[!] {}", e));
                        }
                        egui_ctx.request_repaint();
                        return;
                    }
                };

                let registry = GameRegistry::new(None);
                let resolver = MetadataResolver::new(
                    registry,
                    cfg.auto_detect_games,
                    &cfg.play_store_country,
                    &cfg.play_store_lang,
                    None,
                );
                let mut presence = PresenceManager::new(
                    &cfg.client_id,
                    &cfg.display.status_display_type,
                    &cfg.display.fallback_image,
                );
                if presence.connect() {
                    if let Ok(mut st) = shared.lock() {
                        st.push_log("[+] Connected to Discord Desktop IPC (Phoenix / Electron)!");
                    }
                } else if let Ok(mut st) = shared.lock() {
                    st.push_log("[!] Waiting for Discord Desktop (will auto-reconnect).");
                }

                let vision = if cfg.vision.enabled {
                    Some(VisionEngine::new(cfg.performance.ocr_threads))
                } else {
                    None
                };
                let grabber = ScreenGrabber::new(
                    &cfg.vision.scrcpy.mode,
                    &cfg.vision.scrcpy.path,
                    &cfg.vision.scrcpy.window_title,
                    cfg.vision.scrcpy.auto_launch,
                    cfg.vision.scrcpy.hidden,
                    cfg.vision.scrcpy.max_size,
                    cfg.vision.scrcpy.max_fps,
                    &cfg.vision.scrcpy.bitrate,
                    cfg.performance.low_priority_process,
                );

                let mut controller =
                    RpcSessionController::new(cfg, adb, resolver, presence, vision, grabber);

                while !stop.load(Ordering::SeqCst) {
                    let mut cycle_logs = Vec::new();
                    let snapshot_payload = controller.tick(|line| cycle_logs.push(line));

                    if let Ok(mut st) = shared.lock() {
                        for l in cycle_logs {
                            st.push_log(l);
                        }
                        st.state = snapshot_payload;
                    }
                    egui_ctx.request_repaint();

                    let total_wait = controller.recommended_sleep();
                    let mut waited = Duration::ZERO;
                    while waited < total_wait && !stop.load(Ordering::SeqCst) {
                        let step = Duration::from_millis(100);
                        std::thread::sleep(step);
                        waited += step;
                    }
                }

                controller.shutdown();
                if let Ok(mut st) = shared.lock() {
                    st.running = false;
                    st.state = SessionStatePayload::default();
                    st.push_log("[*] Stopped Discord RPC.");
                }
                egui_ctx.request_repaint();
            }));
        }
    }

    fn stop(&self) {
        self.stop_flag.store(true, Ordering::SeqCst);
        if let Ok(mut slot) = self.worker_handle.lock() {
            if let Some(h) = slot.take() {
                std::thread::spawn(move || {
                    let _ = h.join();
                });
            }
        }
        if let Ok(mut st) = self.shared.lock() {
            st.running = false;
        }
    }

    fn toggle(&self, ctx: &egui::Context) {
        let is_running = self.shared.lock().map(|s| s.running).unwrap_or(false);
        if is_running {
            self.stop();
        } else {
            self.start(ctx);
        }
    }

    fn restart_if_running(&self, ctx: &egui::Context) {
        let was_running = self.shared.lock().map(|s| s.running).unwrap_or(false);
        if was_running {
            self.stop_flag.store(true, Ordering::SeqCst);
            if let Ok(mut slot) = self.worker_handle.lock() {
                if let Some(h) = slot.take() {
                    let _ = h.join();
                }
            }
            self.start(ctx);
        }
    }
}

fn trigger_clean_exit(
    quitting: &Arc<AtomicBool>,
    engine: &RpcEngineControl,
    hwnd_cache: &Arc<AtomicIsize>,
) {
    if quitting.swap(true, Ordering::SeqCst) {
        return;
    }
    engine.stop_flag.store(true, Ordering::SeqCst);
    drop_tray_icon_now();

    let hwnd = resolve_main_hwnd(hwnd_cache);
    if !hwnd.is_null() {
        unsafe {
            ShowWindow(hwnd, SW_HIDE);
        }
    }

    let worker_slot = Arc::clone(&engine.worker_handle);
    std::thread::spawn(move || {
        let t0 = Instant::now();
        while t0.elapsed() < Duration::from_millis(850) {
            let finished = worker_slot
                .lock()
                .map(|g| g.as_ref().map(|h| h.is_finished()).unwrap_or(true))
                .unwrap_or(true);
            if finished {
                break;
            }
            std::thread::sleep(Duration::from_millis(25));
        }
        kill_any_managed_scrcpy();
        std::process::exit(0);
    });

    if !hwnd.is_null() {
        unsafe {
            let _ = DestroyWindow(hwnd);
        }
    }
}

struct DiscordRpcGui {
    config_path: Option<PathBuf>,
    config: AppConfig,
    form: AppConfig,
    form_phone_port: String,
    form_check_interval: String,
    form_grace_sec: String,
    form_vis_interval: String,
    form_in_match_interval: String,
    form_idle_interval: String,
    toast_msg: String,

    active_tab: Tab,
    games_search: String,
    in_tray: Arc<AtomicBool>,
    quitting: Arc<AtomicBool>,
    hwnd_cache: Arc<AtomicIsize>,

    shared: Arc<Mutex<SharedWorkerState>>,
    engine: RpcEngineControl,

    brand_tex: TextureHandle,
    game_textures: HashMap<String, TextureHandle>,
    pending_icons: Arc<Mutex<HashMap<String, Option<(Vec<u8>, u32, u32)>>>>,
}

impl DiscordRpcGui {
    fn new(
        cc: &eframe::CreationContext<'_>,
        config_path: Option<PathBuf>,
        mut cfg: AppConfig,
        start_minimized: bool,
    ) -> Self {
        cfg.start_with_windows = is_startup_enabled();
        let (b_rgba, bw, bh) = load_embedded_icon_rgba(128);
        let brand_img = egui::ColorImage::from_rgba_unmultiplied([bw as usize, bh as usize], &b_rgba);
        let brand_tex =
            cc.egui_ctx
                .load_texture("brand_logo", brand_img, TextureOptions::LINEAR);

        let menu = Menu::new();
        let item_open = MenuItem::new(tr(&cfg.language, "tray_open"), true, None);
        let item_toggle = MenuItem::new(tr(&cfg.language, "tray_toggle"), true, None);
        let item_quit = MenuItem::new(tr(&cfg.language, "tray_quit"), true, None);
        let tray_id_open = item_open.id().clone();
        let tray_id_toggle = item_toggle.id().clone();
        let tray_id_quit = item_quit.id().clone();
        let _ = menu.append(&item_open);
        let _ = menu.append(&item_toggle);
        let _ = menu.append(&item_quit);

        let (t_rgba, tw, th) = load_embedded_icon_rgba(32);
        let tray_icon = TrayIconImage::from_rgba(t_rgba, tw, th)
            .ok()
            .and_then(|ic| {
                TrayIconBuilder::new()
                    .with_tooltip(format!("{} v{}", APP_NAME, APP_VERSION))
                    .with_menu(Box::new(menu))
                    .with_icon(ic)
                    .build()
                    .ok()
            });

        TRAY_UI_HOLDER.with(|cell| {
            *cell.borrow_mut() = Some(TrayUiHolder {
                tray_icon,
                item_open,
                item_toggle,
                item_quit,
            });
        });

        let shared = Arc::new(Mutex::new(SharedWorkerState::default()));
        let stop_flag = Arc::new(AtomicBool::new(false));
        let worker_handle = Arc::new(Mutex::new(None));
        let live_config = Arc::new(Mutex::new(cfg.clone()));
        let engine = RpcEngineControl {
            shared: Arc::clone(&shared),
            stop_flag,
            worker_handle,
            live_config,
        };

        let in_tray = Arc::new(AtomicBool::new(start_minimized));
        let quitting = Arc::new(AtomicBool::new(false));
        let hwnd_cache = Arc::new(AtomicIsize::new(0));
        let _ = resolve_main_hwnd(&hwnd_cache);

        // Register direct Win32 tray callbacks so Open / Start-Stop / Quit work immediately
        // even while the eframe HWND is hidden in the System Tray (when RedrawRequested is paused).
        {
            let in_tray_cb = Arc::clone(&in_tray);
            let hwnd_cb = Arc::clone(&hwnd_cache);
            let ctx_cb = cc.egui_ctx.clone();
            TrayIconEvent::set_event_handler(Some(move |ev: TrayIconEvent| {
                if let TrayIconEvent::DoubleClick { .. } = ev {
                    in_tray_cb.store(false, Ordering::SeqCst);
                    show_and_focus_main_window(&hwnd_cb, &ctx_cb);
                }
            }));
        }
        {
            let in_tray_cb = Arc::clone(&in_tray);
            let quitting_cb = Arc::clone(&quitting);
            let hwnd_cb = Arc::clone(&hwnd_cache);
            let engine_cb = engine.clone();
            let ctx_cb = cc.egui_ctx.clone();
            MenuEvent::set_event_handler(Some(move |ev: MenuEvent| {
                if ev.id == tray_id_open {
                    in_tray_cb.store(false, Ordering::SeqCst);
                    show_and_focus_main_window(&hwnd_cb, &ctx_cb);
                } else if ev.id == tray_id_toggle {
                    engine_cb.toggle(&ctx_cb);
                } else if ev.id == tray_id_quit {
                    trigger_clean_exit(&quitting_cb, &engine_cb, &hwnd_cb);
                }
            }));
        }

        let gui = Self {
            config_path,
            form: cfg.clone(),
            form_phone_port: cfg.phone_port.to_string(),
            form_check_interval: format!("{:.1}", cfg.check_interval_sec),
            form_grace_sec: format!("{:.0}", cfg.grace_period_sec),
            form_vis_interval: format!("{:.1}", cfg.vision.interval_sec),
            form_in_match_interval: format!("{:.1}", cfg.performance.in_match_vision_interval_sec),
            form_idle_interval: format!("{:.1}", cfg.performance.idle_check_interval_sec),
            config: cfg,
            toast_msg: String::new(),
            active_tab: Tab::Overview,
            games_search: String::new(),
            in_tray,
            quitting,
            hwnd_cache,
            shared,
            engine,
            brand_tex,
            game_textures: HashMap::new(),
            pending_icons: Arc::new(Mutex::new(HashMap::new())),
        };

        gui.rescan_games_async();
        if gui.config.auto_start_rpc {
            gui.start_rpc(&cc.egui_ctx);
        }
        if gui.config.updates.check_on_startup {
            gui.check_updates_async(true);
        }
        gui
    }

    fn sync_form_from_config(&mut self) {
        self.form = self.config.clone();
        self.form_phone_port = self.config.phone_port.to_string();
        self.form_check_interval = format!("{:.1}", self.config.check_interval_sec);
        self.form_grace_sec = format!("{:.0}", self.config.grace_period_sec);
        self.form_vis_interval = format!("{:.1}", self.config.vision.interval_sec);
        self.form_in_match_interval =
            format!("{:.1}", self.config.performance.in_match_vision_interval_sec);
        self.form_idle_interval =
            format!("{:.1}", self.config.performance.idle_check_interval_sec);
    }

    fn push_live_config(&self) {
        if let Ok(mut lc) = self.engine.live_config.lock() {
            *lc = self.config.clone();
        }
    }

    fn start_rpc(&self, ctx: &egui::Context) {
        self.push_live_config();
        self.engine.start(ctx);
    }

    fn toggle_rpc(&self, ctx: &egui::Context) {
        self.push_live_config();
        self.engine.toggle(ctx);
    }

    fn restart_rpc_if_running(&self, ctx: &egui::Context) {
        self.push_live_config();
        self.engine.restart_if_running(ctx);
    }

    fn rescan_games_async(&self) {
        let shared = Arc::clone(&self.shared);
        let cfg = self.config.clone();
        std::thread::spawn(move || {
            let mut detected = HashSet::new();
            if let Ok(mut adb) = AdbClient::new(
                &cfg.adb_path,
                &cfg.connection_mode,
                &cfg.phone_ip,
                cfg.phone_port,
            ) {
                if adb.ensure_connected().ok().flatten().is_some() {
                    detected = adb.get_installed_game_packages();
                }
            }
            let mut reg = GameRegistry::new(None);
            let reg_pkgs: HashSet<String> = reg.all_packages().keys().cloned().collect();
            let mut resolver = MetadataResolver::new(
                reg,
                cfg.auto_detect_games,
                &cfg.play_store_country,
                &cfg.play_store_lang,
                None,
            );

            let mut all: Vec<String> = detected.union(&reg_pkgs).cloned().collect();
            all.sort();
            let mut rows = Vec::new();
            for pkg in all {
                let meta = resolver.resolve(&pkg, &detected);
                rows.push(GameRow {
                    package: pkg.clone(),
                    name: meta.name,
                    detector: meta.detector,
                    on_device: detected.contains(&pkg),
                });
            }
            rows.sort_by(|a, b| {
                b.on_device
                    .cmp(&a.on_device)
                    .then_with(|| a.name.to_lowercase().cmp(&b.name.to_lowercase()))
            });
            if let Ok(mut st) = shared.lock() {
                st.games = rows;
            }
        });
    }

    fn check_updates_async(&self, silent_if_latest: bool) {
        let shared = Arc::clone(&self.shared);
        let tok = self.config.updates.github_token.clone();
        if !silent_if_latest {
            if let Ok(mut st) = shared.lock() {
                st.update_status = "Checking GitHub Releases...".into();
            }
        }
        std::thread::spawn(move || {
            let info = check_for_updates(&tok);
            if let Ok(mut st) = shared.lock() {
                if !info.error.is_empty() {
                    if !silent_if_latest {
                        st.update_status = info.error.clone();
                    }
                } else if info.is_update_available {
                    st.update_status = format!(
                        "Update available: v{} (current: v{})",
                        info.latest_version, info.current_version
                    );
                } else if !silent_if_latest {
                    st.update_status = format!(
                        "✓ Up to date (v{} • auth: {})",
                        info.current_version, info.auth_source
                    );
                }
                st.update_info = Some(info);
            }
        });
    }

    fn download_and_install_update(&mut self, ctx: &egui::Context) {
        let info_opt = self
            .shared
            .lock()
            .ok()
            .and_then(|s| s.update_info.clone());
        let Some(info) = info_opt else { return };
        let shared = Arc::clone(&self.shared);
        let tok = self.config.updates.github_token.clone();
        let egui_ctx = ctx.clone();

        if let Ok(mut st) = shared.lock() {
            st.downloading = true;
            st.download_progress = 0.0;
            st.update_status = format!("Downloading v{}...", info.latest_version);
        }

        std::thread::spawn(move || {
            let dest = env::temp_dir().join(format!(
                "Discord-RPC-Android-v{}.exe",
                info.latest_version
            ));
            let res = download_update_asset(&info, &dest, &tok, |done, total| {
                if let Ok(mut st) = shared.lock() {
                    if total > 0 {
                        st.download_progress = (done as f32 / total as f32).clamp(0.0, 1.0);
                    }
                }
                egui_ctx.request_repaint();
            });
            if let Ok(mut st) = shared.lock() {
                st.downloading = false;
                match res {
                    Ok(p) => {
                        st.download_progress = 1.0;
                        st.update_status = "✓ Downloaded! Applying update...".into();
                        st.ready_update_exe = Some(p);
                    }
                    Err(e) => {
                        st.update_status = format!("Download error: {}", e);
                    }
                }
            }
            egui_ctx.request_repaint();
        });
    }

    fn get_or_load_game_texture(&mut self, ctx: &egui::Context, url: &str) -> TextureHandle {
        if url.is_empty() || !url.starts_with("http") {
            return self.brand_tex.clone();
        }
        if let Some(tex) = self.game_textures.get(url) {
            return tex.clone();
        }

        let mut ready_rgba = None;
        let mut need_spawn = false;
        if let Ok(mut pend) = self.pending_icons.lock() {
            match pend.get(url) {
                Some(Some(data)) => ready_rgba = Some(data.clone()),
                Some(None) => {}
                None => {
                    pend.insert(url.to_string(), None);
                    need_spawn = true;
                }
            }
        }

        if let Some((rgba, w, h)) = ready_rgba {
            let img = egui::ColorImage::from_rgba_unmultiplied([w as usize, h as usize], &rgba);
            let tex = ctx.load_texture(url, img, TextureOptions::LINEAR);
            self.game_textures.insert(url.to_string(), tex.clone());
            return tex;
        }

        if need_spawn {
            let pend_arc = Arc::clone(&self.pending_icons);
            let url_owned = url.to_string();
            let ctx_clone = ctx.clone();
            std::thread::spawn(move || {
                let icons_dir = base_dir().join("cache").join("icons");
                let _ = fs::create_dir_all(&icons_dir);
                let mut sha = Sha1::new();
                sha.update(url_owned.as_bytes());
                let hash = &sha.digest().to_string()[..16];
                let cache_file = icons_dir.join(format!("{}.png", hash));

                let raw_bytes = if cache_file.is_file() {
                    fs::read(&cache_file).ok()
                } else {
                    ureq::get(&url_owned)
                        .timeout(Duration::from_secs(6))
                        .call()
                        .ok()
                        .and_then(|resp| {
                            let mut b = Vec::new();
                            std::io::Read::read_to_end(&mut resp.into_reader(), &mut b).ok()?;
                            let _ = fs::write(&cache_file, &b);
                            Some(b)
                        })
                };

                if let Some(bytes) = raw_bytes {
                    if let Ok(img) = image::load_from_memory(&bytes) {
                        let resized =
                            img.resize_exact(96, 96, image::imageops::FilterType::Lanczos3);
                        let rgba = resized.to_rgba8();
                        if let Ok(mut p) = pend_arc.lock() {
                            p.insert(url_owned, Some((rgba.into_raw(), 96, 96)));
                        }
                        ctx_clone.request_repaint();
                    }
                }
            });
        }

        self.brand_tex.clone()
    }

    fn launch_visible_scrcpy(&self) {
        let Some(scrcpy) = find_scrcpy_executable(&self.config.vision.scrcpy.path) else {
            return;
        };
        let serial = self
            .shared
            .lock()
            .ok()
            .map(|s| s.state.serial.clone())
            .unwrap_or_default();
        let mut cmd = Command::new(scrcpy);
        if !serial.is_empty() {
            cmd.args(["-s", &serial]);
        }
        cmd.arg("--no-audio")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(0x0800_0000);
        let _ = cmd.spawn();
    }
}

impl eframe::App for DiscordRpcGui {
    fn on_exit(&mut self, _gl: Option<&eframe::glow::Context>) {
        self.engine.stop_flag.store(true, Ordering::SeqCst);
        drop_tray_icon_now();
        kill_any_managed_scrcpy();
    }

    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        let _ = resolve_main_hwnd(&self.hwnd_cache);

        // Self-update relaunch check
        if let Some(new_exe) = self
            .shared
            .lock()
            .ok()
            .and_then(|mut s| s.ready_update_exe.take())
        {
            if let Ok(cur_exe) = env::current_exe() {
                if launch_self_update_helper(&new_exe, &cur_exe) {
                    trigger_clean_exit(&self.quitting, &self.engine, &self.hwnd_cache);
                    return;
                }
            }
        }

        if ctx.input(|i| i.viewport().close_requested()) && !self.quitting.load(Ordering::SeqCst) {
            ctx.send_viewport_cmd(ViewportCommand::CancelClose);
            self.in_tray.store(true, Ordering::SeqCst);
            hide_main_window(&self.hwnd_cache, ctx);
            return;
        }

        if self.in_tray.load(Ordering::SeqCst) {
            return;
        }
        ctx.request_repaint_after(Duration::from_secs(1));

        let mut visuals = egui::Visuals::dark();
        visuals.panel_fill = BG_MAIN;
        visuals.window_fill = BG_CARD;
        visuals.widgets.noninteractive.bg_fill = BG_CARD;
        visuals.widgets.inactive.bg_fill = BG_CARD_ALT;
        ctx.set_visuals(visuals);

        let (running, snap, logs_snapshot) = {
            let g = self.shared.lock().unwrap();
            (g.running, g.state.clone(), g.logs.clone())
        };
        let lang = self.config.language.clone();

        // Left Sidebar
        egui::SidePanel::left("sidebar_panel")
            .resizable(false)
            .exact_width(248.0)
            .frame(egui::Frame::none().fill(BG_SIDEBAR).inner_margin(14.0))
            .show(ctx, |ui| {
                ui.horizontal(|ui| {
                    ui.add(
                        egui::Image::new(&self.brand_tex)
                            .fit_to_exact_size(Vec2::splat(38.0))
                            .rounding(8.0),
                    );
                    ui.vertical(|ui| {
                        ui.label(
                            RichText::new("Discord RPC")
                                .size(16.5)
                                .strong()
                                .color(TEXT_PRIMARY),
                        );
                        ui.label(
                            RichText::new(format!("Rust • v{}", APP_VERSION))
                                .size(11.5)
                                .color(TEXT_SUBTLE),
                        );
                    });
                });

                ui.add_space(14.0);
                for (tab, key) in [
                    (Tab::Overview, "nav_overview"),
                    (Tab::Games, "nav_games"),
                    (Tab::Settings, "nav_settings"),
                    (Tab::Updates, "nav_updates"),
                    (Tab::Logs, "nav_logs"),
                ] {
                    let selected = self.active_tab == tab;
                    let fill = if selected { BLURPLE } else { Color32::TRANSPARENT };
                    let color = if selected { TEXT_PRIMARY } else { TEXT_MUTED };
                    let btn = egui::Button::new(
                        RichText::new(format!("  {}", tr(&lang, key)))
                            .size(13.5)
                            .strong()
                            .color(color),
                    )
                    .fill(fill)
                    .rounding(8.0)
                    .min_size(Vec2::new(ui.available_width(), 36.0));

                    if ui.add(btn).clicked() {
                        self.active_tab = tab;
                    }
                    ui.add_space(3.0);
                }

                ui.with_layout(egui::Layout::bottom_up(egui::Align::Min), |ui| {
                    ui.add_space(4.0);
                    ui.horizontal(|ui| {
                        let w = (ui.available_width() - 6.0) * 0.5;
                        if ui
                            .add_sized(
                                [w, 32.0],
                                egui::Button::new(
                                    RichText::new(tr(&lang, "btn_open_scrcpy"))
                                        .size(11.5)
                                        .strong(),
                                )
                                .fill(BG_CARD_ALT)
                                .rounding(8.0),
                            )
                            .clicked()
                        {
                            self.launch_visible_scrcpy();
                        }
                        if ui
                            .add_sized(
                                [w, 32.0],
                                egui::Button::new(
                                    RichText::new(tr(&lang, "btn_hide_tray"))
                                        .size(11.5)
                                        .strong(),
                                )
                                .fill(BG_CARD_ALT)
                                .rounding(8.0),
                            )
                            .clicked()
                        {
                            self.in_tray.store(true, Ordering::SeqCst);
                            hide_main_window(&self.hwnd_cache, ctx);
                        }
                    });

                    ui.add_space(6.0);
                    let cta_text = if running {
                        tr(&lang, "btn_stop_rpc")
                    } else {
                        tr(&lang, "btn_start_rpc")
                    };
                    let cta_col = if running { RED } else { GREEN };
                    if ui
                        .add_sized(
                            [ui.available_width(), 40.0],
                            egui::Button::new(
                                RichText::new(cta_text)
                                    .size(13.5)
                                    .strong()
                                    .color(Color32::WHITE),
                            )
                            .fill(cta_col)
                            .rounding(10.0),
                        )
                        .clicked()
                    {
                        self.toggle_rpc(ctx);
                    }

                    ui.add_space(8.0);
                    egui::Frame::none()
                        .fill(BG_CARD)
                        .stroke(Stroke::new(1.0_f32, BORDER))
                        .rounding(10.0)
                        .inner_margin(10.0)
                        .show(ui, |ui| {
                            ui.set_width(ui.available_width());
                            if snap.adb_connected {
                                let model = if snap.device_model.is_empty() {
                                    "Android"
                                } else {
                                    &snap.device_model
                                };
                                ui.label(
                                    RichText::new(format!(
                                        "● {} ({})",
                                        model, snap.connection_kind
                                    ))
                                    .size(12.0)
                                    .strong()
                                    .color(GREEN),
                                );
                                let bat_txt = snap
                                    .battery
                                    .map(|b| format!("{}% • ", b))
                                    .unwrap_or_default();
                                ui.label(
                                    RichText::new(format!("{}{}", bat_txt, snap.serial))
                                        .size(11.0)
                                        .color(TEXT_SUBTLE),
                                );
                            } else {
                                ui.label(
                                    RichText::new(tr(&lang, "sb_phone_disconnected"))
                                        .size(12.0)
                                        .strong()
                                        .color(RED),
                                );
                                ui.label(
                                    RichText::new(tr(&lang, "sb_waiting_adb"))
                                        .size(11.0)
                                        .color(TEXT_SUBTLE),
                                );
                            }
                            ui.add_space(4.0);
                            if snap.discord_connected {
                                ui.label(
                                    RichText::new(tr(&lang, "sb_discord_connected"))
                                        .size(12.0)
                                        .strong()
                                        .color(GREEN),
                                );
                            } else {
                                ui.label(
                                    RichText::new(tr(&lang, "sb_discord_waiting"))
                                        .size(12.0)
                                        .strong()
                                        .color(YELLOW),
                                );
                            }
                        });

                    ui.add_space(8.0);
                    ui.horizontal(|ui| {
                        let w = (ui.available_width() - 6.0) * 0.5;
                        for (code, lbl) in [("en", "English"), ("vi", "Tiếng Việt")] {
                            let active = normalize_language(&self.config.language) == code;
                            if ui
                                .add_sized(
                                    [w, 28.0],
                                    egui::Button::new(
                                        RichText::new(lbl).size(11.5).strong().color(TEXT_PRIMARY),
                                    )
                                    .fill(if active { BLURPLE } else { BG_CARD })
                                    .rounding(7.0),
                                )
                                .clicked()
                                && !active
                            {
                                self.config.language = code.to_string();
                                self.form.language = code.to_string();
                                refresh_tray_menu_labels(&self.config.language);
                                let _ = save_config(&self.config, self.config_path.as_deref());
                                self.restart_rpc_if_running(ctx);
                            }
                        }
                    });
                    ui.label(
                        RichText::new(tr(&lang, "lang_label"))
                            .size(10.0)
                            .strong()
                            .color(TEXT_SUBTLE),
                    );
                });
            });

        // Main Central Panel
        egui::CentralPanel::default()
            .frame(egui::Frame::none().fill(BG_MAIN).inner_margin(20.0))
            .show(ctx, |ui| match self.active_tab {
                Tab::Overview => self.render_overview(ui, ctx, running, &snap, &logs_snapshot),
                Tab::Games => self.render_games(ui),
                Tab::Settings => self.render_settings(ui, ctx),
                Tab::Updates => self.render_updates(ui, ctx),
                Tab::Logs => self.render_logs(ui, &logs_snapshot),
            });
    }
}

impl DiscordRpcGui {
    fn render_overview(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        running: bool,
        snap: &SessionStatePayload,
        logs: &[String],
    ) {
        let lang = self.config.language.clone();
        ui.horizontal(|ui| {
            ui.label(
                RichText::new(tr(&lang, "ov_title"))
                    .size(21.0)
                    .strong()
                    .color(TEXT_PRIMARY),
            );
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                let (badge_txt, badge_col) = if running {
                    (tr(&lang, "badge_running"), GREEN)
                } else {
                    (tr(&lang, "badge_stopped"), BG_CARD_ALT)
                };
                egui::Frame::none()
                    .fill(badge_col)
                    .rounding(8.0)
                    .inner_margin(egui::Margin::symmetric(10.0, 5.0))
                    .show(ui, |ui| {
                        ui.label(
                            RichText::new(badge_txt)
                                .size(11.5)
                                .strong()
                                .color(Color32::WHITE),
                        );
                    });
            });
        });

        ui.add_space(12.0);
        let game_tex = self.get_or_load_game_texture(ctx, &snap.icon_url);

        // Live Rich Presence Preview Card
        egui::Frame::none()
            .fill(BG_DARKEST)
            .stroke(Stroke::new(1.0_f32, BORDER))
            .rounding(14.0)
            .inner_margin(18.0)
            .show(ui, |ui| {
                ui.set_width(ui.available_width());
                ui.label(
                    RichText::new(tr(&lang, "rpc_preview_header"))
                        .size(10.5)
                        .strong()
                        .color(TEXT_SUBTLE),
                );
                ui.add_space(10.0);
                ui.horizontal(|ui| {
                    ui.add(
                        egui::Image::new(&game_tex)
                            .fit_to_exact_size(Vec2::splat(72.0))
                            .rounding(14.0),
                    );
                    ui.add_space(10.0);
                    ui.vertical(|ui| {
                        let title = if !snap.details.is_empty() {
                            &snap.details
                        } else {
                            tr(&lang, "rpc_waiting_title")
                        };
                        let sub = if !snap.state.is_empty() {
                            &snap.state
                        } else {
                            tr(&lang, "rpc_waiting_state")
                        };
                        ui.label(
                            RichText::new(title)
                                .size(17.0)
                                .strong()
                                .color(TEXT_PRIMARY),
                        );
                        ui.label(RichText::new(sub).size(13.0).color(TEXT_MUTED));
                        ui.add_space(4.0);
                        let elapsed = format_elapsed(snap.session_start_sec);
                        ui.label(
                            RichText::new(format!("●  {} elapsed", elapsed))
                                .size(12.0)
                                .strong()
                                .color(GREEN),
                        );
                    });
                });
            });

        ui.add_space(12.0);

        // 3 Metric Cards
        ui.columns(3, |cols| {
            metric_card(
                &mut cols[0],
                tr(&lang, "metric_adb_title"),
                if snap.adb_connected {
                    format!("{} • Connected", snap.connection_kind)
                } else {
                    tr(&lang, "metric_adb_disconnected").to_string()
                },
                if snap.adb_connected { GREEN } else { RED },
                if snap.adb_connected {
                    format!("{} {}", snap.device_model, snap.serial)
                } else {
                    tr(&lang, "metric_adb_waiting").to_string()
                },
            );

            metric_card(
                &mut cols[1],
                tr(&lang, "metric_perf_title"),
                format!(
                    "{} ({}T)",
                    preset_key_to_label(&self.config.performance.preset, &lang),
                    self.config.performance.ocr_threads
                ),
                TEXT_PRIMARY,
                format!(
                    "Source: {}{}",
                    snap.capture_source,
                    if snap.settled_in_match {
                        " • Locked"
                    } else {
                        ""
                    }
                ),
            );

            metric_card(
                &mut cols[2],
                tr(&lang, "metric_app_title"),
                if !snap.active_game.is_empty() {
                    snap.active_game.clone()
                } else {
                    tr(&lang, "metric_app_not_in_game").to_string()
                },
                if !snap.active_game.is_empty() {
                    GREEN
                } else {
                    TEXT_PRIMARY
                },
                if !snap.foreground_package.is_empty() {
                    snap.foreground_package.clone()
                } else {
                    "—".into()
                },
            );
        });

        ui.add_space(10.0);

        // Quick Toggles Row
        egui::Frame::none()
            .fill(BG_CARD)
            .stroke(Stroke::new(1.0_f32, BORDER))
            .rounding(10.0)
            .inner_margin(10.0)
            .show(ui, |ui| {
                ui.horizontal(|ui| {
                    let mut changed = false;
                    if ui
                        .checkbox(&mut self.config.vision.enabled, tr(&lang, "quick_vision"))
                        .changed()
                    {
                        changed = true;
                    }
                    ui.add_space(10.0);
                    if ui
                        .checkbox(
                            &mut self.config.vision.scrcpy.hidden,
                            tr(&lang, "quick_hidden_scrcpy"),
                        )
                        .changed()
                    {
                        changed = true;
                    }
                    ui.add_space(10.0);
                    if ui
                        .checkbox(
                            &mut self.config.display.reset_timer_on_match,
                            tr(&lang, "quick_reset_timer"),
                        )
                        .changed()
                    {
                        changed = true;
                    }

                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        let mut preset = self.config.performance.preset.clone();
                        egui::ComboBox::from_id_salt("quick_cpu_preset")
                            .selected_text(preset_key_to_label(&preset, &lang))
                            .show_ui(ui, |ui| {
                                for k in ["eco", "balanced", "fast"] {
                                    if ui
                                        .selectable_value(
                                            &mut preset,
                                            k.to_string(),
                                            preset_key_to_label(k, &lang),
                                        )
                                        .changed()
                                    {
                                        apply_performance_preset(&mut self.config, &preset);
                                        changed = true;
                                    }
                                }
                            });
                        ui.label(RichText::new("CPU:").size(12.0).color(TEXT_MUTED));
                    });

                    if changed {
                        self.sync_form_from_config();
                        let _ = save_config(&self.config, self.config_path.as_deref());
                        self.restart_rpc_if_running(ctx);
                    }
                });
            });

        ui.add_space(10.0);
        ui.label(
            RichText::new(tr(&lang, "recent_activity"))
                .size(11.0)
                .strong()
                .color(TEXT_SUBTLE),
        );
        ui.add_space(4.0);

        egui::Frame::none()
            .fill(BG_DARKEST)
            .stroke(Stroke::new(1.0_f32, BORDER))
            .rounding(10.0)
            .inner_margin(10.0)
            .show(ui, |ui| {
                egui::ScrollArea::vertical()
                    .stick_to_bottom(true)
                    .max_height(ui.available_height().max(90.0))
                    .show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        let start = logs.len().saturating_sub(25);
                        for line in &logs[start..] {
                            ui.label(
                                RichText::new(line)
                                    .monospace()
                                    .size(11.5)
                                    .color(TEXT_MUTED),
                            );
                        }
                    });
            });
    }

    fn render_games(&mut self, ui: &mut egui::Ui) {
        let lang = self.config.language.clone();
        ui.horizontal(|ui| {
            ui.label(
                RichText::new(tr(&lang, "games_title"))
                    .size(20.0)
                    .strong()
                    .color(TEXT_PRIMARY),
            );
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if ui
                    .add(
                        egui::Button::new(
                            RichText::new(tr(&lang, "btn_rescan"))
                                .strong()
                                .color(Color32::WHITE),
                        )
                        .fill(BLURPLE)
                        .rounding(8.0),
                    )
                    .clicked()
                {
                    self.rescan_games_async();
                }
            });
        });

        ui.add_space(10.0);
        ui.add_sized(
            [ui.available_width(), 34.0],
            egui::TextEdit::singleline(&mut self.games_search)
                .hint_text("Search game or package (pubg, garena, zzz...)"),
        );
        ui.add_space(10.0);

        let rows = self
            .shared
            .lock()
            .map(|s| s.games.clone())
            .unwrap_or_default();
        let q = self.games_search.trim().to_lowercase();

        egui::ScrollArea::vertical().show(ui, |ui| {
            for r in rows {
                if !q.is_empty()
                    && !r.name.to_lowercase().contains(&q)
                    && !r.package.to_lowercase().contains(&q)
                {
                    continue;
                }
                egui::Frame::none()
                    .fill(BG_CARD)
                    .stroke(Stroke::new(1.0_f32, BORDER))
                    .rounding(10.0)
                    .inner_margin(12.0)
                    .show(ui, |ui| {
                        ui.horizontal(|ui| {
                            ui.vertical(|ui| {
                                ui.label(
                                    RichText::new(&r.name)
                                        .size(14.5)
                                        .strong()
                                        .color(TEXT_PRIMARY),
                                );
                                ui.label(
                                    RichText::new(&r.package)
                                        .monospace()
                                        .size(11.5)
                                        .color(TEXT_SUBTLE),
                                );
                            });
                            ui.with_layout(
                                egui::Layout::right_to_left(egui::Align::Center),
                                |ui| {
                                    let is_pubg = r.detector == "pubg_mobile";
                                    let badge_col = if is_pubg { BLURPLE } else { BG_CARD_ALT };
                                    let badge_lbl = if is_pubg { "PUBG VISION" } else { "PLAYING" };
                                    egui::Frame::none()
                                        .fill(badge_col)
                                        .rounding(6.0)
                                        .inner_margin(egui::Margin::symmetric(8.0, 4.0))
                                        .show(ui, |ui| {
                                            ui.label(
                                                RichText::new(badge_lbl)
                                                    .size(10.5)
                                                    .strong()
                                                    .color(Color32::WHITE),
                                            );
                                        });
                                    if r.on_device {
                                        ui.label(
                                            RichText::new("● On Device")
                                                .size(11.5)
                                                .strong()
                                                .color(GREEN),
                                        );
                                    }
                                },
                            );
                        });
                    });
                ui.add_space(6.0);
            }
        });
    }

    fn render_settings(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let lang = self.config.language.clone();
        ui.horizontal(|ui| {
            ui.label(
                RichText::new(tr(&lang, "settings_title"))
                    .size(20.0)
                    .strong()
                    .color(TEXT_PRIMARY),
            );
            if !self.toast_msg.is_empty() {
                ui.add_space(12.0);
                ui.label(RichText::new(&self.toast_msg).size(12.5).color(GREEN));
            }
        });
        ui.add_space(10.0);

        egui::ScrollArea::vertical()
            .max_height(ui.available_height() - 52.0)
            .show(ui, |ui| {
                section_card(ui, "Performance & Startup", |ui| {
                    ui.horizontal(|ui| {
                        ui.label("CPU Preset:");
                        for k in ["eco", "balanced", "fast"] {
                            if ui
                                .selectable_label(
                                    self.form.performance.preset == k,
                                    preset_key_to_label(k, &lang),
                                )
                                .clicked()
                            {
                                apply_performance_preset(&mut self.form, k);
                                self.form_check_interval =
                                    format!("{:.1}", self.form.check_interval_sec);
                                self.form_vis_interval =
                                    format!("{:.1}", self.form.vision.interval_sec);
                                self.form_in_match_interval = format!(
                                    "{:.1}",
                                    self.form.performance.in_match_vision_interval_sec
                                );
                                self.form_idle_interval = format!(
                                    "{:.1}",
                                    self.form.performance.idle_check_interval_sec
                                );
                            }
                        }
                    });
                    ui.add(
                        egui::Slider::new(&mut self.form.performance.ocr_threads, 1..=4)
                            .text("OCR CPU Threads"),
                    );
                    ui.checkbox(
                        &mut self.form.performance.low_priority_process,
                        "Run at Below-Normal priority (keeps PC games smooth)",
                    );
                    ui.checkbox(
                        &mut self.form.start_with_windows,
                        "Launch automatically with Windows",
                    );
                    ui.checkbox(
                        &mut self.form.start_minimized,
                        "Start minimized to System Tray",
                    );
                    ui.checkbox(
                        &mut self.form.auto_start_rpc,
                        "Auto-start RPC when app opens",
                    );
                });

                section_card(ui, "Android ADB & Wi-Fi", |ui| {
                    ui.horizontal(|ui| {
                        ui.label("Connection Mode:");
                        for m in ["auto", "wifi", "usb"] {
                            ui.selectable_value(&mut self.form.connection_mode, m.into(), m);
                        }
                    });
                    labeled_edit(ui, "Fallback Phone IP:", &mut self.form.phone_ip);
                    labeled_edit(ui, "Wi-Fi ADB Port:", &mut self.form_phone_port);
                    labeled_edit(ui, "adb.exe Path:", &mut self.form.adb_path);
                    labeled_edit(
                        ui,
                        "ADB polling interval (sec):",
                        &mut self.form_check_interval,
                    );
                    labeled_edit(
                        ui,
                        "App-switch grace period (sec):",
                        &mut self.form_grace_sec,
                    );
                    ui.checkbox(
                        &mut self.form.auto_detect_games,
                        "Auto-detect new games via Google Play Store",
                    );
                });

                section_card(ui, "PUBG Mobile Vision OCR & scrcpy", |ui| {
                    ui.checkbox(
                        &mut self.form.vision.enabled,
                        "Enable PUBG Mobile 8-stage ONNX Vision OCR",
                    );
                    labeled_edit(
                        ui,
                        "Lobby OCR interval (sec):",
                        &mut self.form_vis_interval,
                    );
                    labeled_edit(
                        ui,
                        "In-match settled OCR interval (sec):",
                        &mut self.form_in_match_interval,
                    );
                    ui.checkbox(
                        &mut self.form.vision.scrcpy.auto_launch,
                        "Auto-launch scrcpy when PUBG Mobile opens",
                    );
                    ui.checkbox(
                        &mut self.form.vision.scrcpy.hidden,
                        "Run scrcpy hidden off-screen (no window)",
                    );
                    labeled_edit(ui, "scrcpy.exe Path:", &mut self.form.vision.scrcpy.path);
                });

                section_card(ui, "Discord Rich Presence Display", |ui| {
                    labeled_edit(ui, "Discord Client ID:", &mut self.form.client_id);
                    ui.checkbox(
                        &mut self.form.display.show_device_info,
                        "Show device model in Discord status",
                    );
                    ui.checkbox(
                        &mut self.form.display.show_battery,
                        "Show battery % in Discord status",
                    );
                    ui.checkbox(
                        &mut self.form.display.reset_timer_on_match,
                        "Reset elapsed timer when entering a new match",
                    );
                });
            });

        ui.add_space(8.0);
        ui.horizontal(|ui| {
            if ui
                .add_sized(
                    [140.0, 38.0],
                    egui::Button::new(RichText::new(tr(&lang, "btn_reset_defaults")).strong())
                        .fill(BG_CARD_ALT)
                        .rounding(8.0),
                )
                .clicked()
            {
                self.form = AppConfig::default();
                self.toast_msg = "Defaults loaded.".into();
            }

            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if ui
                    .add_sized(
                        [160.0, 38.0],
                        egui::Button::new(
                            RichText::new(tr(&lang, "btn_save_apply"))
                                .strong()
                                .color(Color32::WHITE),
                        )
                        .fill(BLURPLE)
                        .rounding(8.0),
                    )
                    .clicked()
                {
                    if let Ok(v) = self.form_phone_port.trim().parse() {
                        self.form.phone_port = v;
                    }
                    if let Ok(v) = self.form_check_interval.trim().parse() {
                        self.form.check_interval_sec = v;
                    }
                    if let Ok(v) = self.form_grace_sec.trim().parse() {
                        self.form.grace_period_sec = v;
                    }
                    if let Ok(v) = self.form_vis_interval.trim().parse() {
                        self.form.vision.interval_sec = v;
                    }
                    if let Ok(v) = self.form_in_match_interval.trim().parse() {
                        self.form.performance.in_match_vision_interval_sec = v;
                    }
                    if let Ok(v) = self.form_idle_interval.trim().parse() {
                        self.form.performance.idle_check_interval_sec = v;
                    }

                    let _ = set_startup_enabled(
                        self.form.start_with_windows,
                        self.form.start_minimized,
                        None,
                    );
                    set_process_low_priority(self.form.performance.low_priority_process);
                    self.config = self.form.clone();
                    match save_config(&self.config, self.config_path.as_deref()) {
                        Ok(_) => {
                            self.toast_msg = "✓ Saved config.json".into();
                            self.restart_rpc_if_running(ctx);
                        }
                        Err(e) => self.toast_msg = e,
                    }
                }
            });
        });
    }

    fn render_updates(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let lang = self.config.language.clone();
        ui.label(
            RichText::new(tr(&lang, "upd_title"))
                .size(20.0)
                .strong()
                .color(TEXT_PRIMARY),
        );
        ui.add_space(10.0);

        let (upd_status, prog, downloading, info_opt) = {
            let g = self.shared.lock().unwrap();
            (
                g.update_status.clone(),
                g.download_progress,
                g.downloading,
                g.update_info.clone(),
            )
        };

        section_card(ui, "Auto-Update (GitHub Releases)", |ui| {
            ui.label(
                RichText::new(format!(
                    "Current: v{} (Native Rust) • Repo: {}",
                    APP_VERSION, GITHUB_REPO
                ))
                .color(TEXT_MUTED),
            );
            if !upd_status.is_empty() {
                ui.label(RichText::new(&upd_status).strong().color(GREEN));
            }
            if downloading || prog > 0.0 {
                ui.add(egui::ProgressBar::new(prog).show_percentage());
            }
            ui.add_space(6.0);
            ui.horizontal(|ui| {
                if ui
                    .add(
                        egui::Button::new(
                            RichText::new(tr(&lang, "btn_check_updates"))
                                .strong()
                                .color(Color32::WHITE),
                        )
                        .fill(BLURPLE)
                        .rounding(8.0),
                    )
                    .clicked()
                {
                    self.check_updates_async(false);
                }

                let can_dl = info_opt
                    .as_ref()
                    .map(|i| i.is_update_available && !downloading)
                    .unwrap_or(false);
                if ui
                    .add_enabled(
                        can_dl,
                        egui::Button::new(
                            RichText::new(tr(&lang, "btn_download_install"))
                                .strong()
                                .color(Color32::WHITE),
                        )
                        .fill(GREEN)
                        .rounding(8.0),
                    )
                    .clicked()
                {
                    self.download_and_install_update(ctx);
                }

                if ui
                    .add(
                        egui::Button::new(tr(&lang, "btn_open_releases"))
                            .fill(BG_CARD_ALT)
                            .rounding(8.0),
                    )
                    .clicked()
                {
                    let url = info_opt
                        .as_ref()
                        .map(|i| i.release_url.clone())
                        .unwrap_or_else(|| format!("https://github.com/{}/releases", GITHUB_REPO));
                    let _ = Command::new("cmd")
                        .args(["/C", "start", "", &url])
                        .creation_flags(0x0800_0000)
                        .spawn();
                }
            });

            if let Some(info) = info_opt {
                if !info.notes.is_empty() {
                    ui.add_space(6.0);
                    egui::Frame::none()
                        .fill(BG_DARKEST)
                        .rounding(8.0)
                        .inner_margin(10.0)
                        .show(ui, |ui| {
                            ui.label(RichText::new(info.notes).size(12.0).color(TEXT_MUTED));
                        });
                }
            }
        });

        section_card(ui, "Windows Installation & Shortcuts", |ui| {
            let installed = is_installed_in_windows();
            let status_txt = if installed {
                format!("Installed in Windows at {}", get_install_dir().display())
            } else {
                format!("Running portable from {}", base_dir().display())
            };
            ui.label(RichText::new(status_txt).color(TEXT_MUTED));
            ui.add_space(6.0);
            ui.horizontal(|ui| {
                if ui
                    .add(
                        egui::Button::new(
                            RichText::new(tr(&lang, "btn_install_win"))
                                .strong()
                                .color(Color32::WHITE),
                        )
                        .fill(BLURPLE)
                        .rounding(8.0),
                    )
                    .clicked()
                {
                    if let Ok((msg, _)) = install_to_windows(true) {
                        self.toast_msg = msg;
                    }
                }
                if ui
                    .add(
                        egui::Button::new(tr(&lang, "btn_desktop_shortcut"))
                            .fill(BG_CARD_ALT)
                            .rounding(8.0),
                    )
                    .clicked()
                {
                    if let Ok(exe) = env::current_exe() {
                        let _ = create_windows_shortcut(
                            &exe,
                            &get_desktop_shortcut_path(),
                            None,
                            exe.parent(),
                        );
                    }
                }
                if ui
                    .add(
                        egui::Button::new(tr(&lang, "btn_open_config_dir"))
                            .fill(BG_CARD_ALT)
                            .rounding(8.0),
                    )
                    .clicked()
                {
                    open_folder_in_explorer(&base_dir());
                }
                if ui
                    .add(
                        egui::Button::new(
                            RichText::new(tr(&lang, "btn_uninstall"))
                                .strong()
                                .color(Color32::WHITE),
                        )
                        .fill(RED)
                        .rounding(8.0),
                    )
                    .clicked()
                {
                    let _ = uninstall_from_windows();
                }
            });
        });
    }

    fn render_logs(&mut self, ui: &mut egui::Ui, logs: &[String]) {
        let lang = self.config.language.clone();
        ui.horizontal(|ui| {
            ui.label(
                RichText::new(tr(&lang, "logs_title"))
                    .size(20.0)
                    .strong()
                    .color(TEXT_PRIMARY),
            );
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if ui
                    .add(
                        egui::Button::new(tr(&lang, "btn_clear_logs"))
                            .fill(BG_CARD_ALT)
                            .rounding(8.0),
                    )
                    .clicked()
                {
                    if let Ok(mut st) = self.shared.lock() {
                        st.logs.clear();
                    }
                }
            });
        });
        ui.add_space(10.0);

        egui::Frame::none()
            .fill(BG_DARKEST)
            .stroke(Stroke::new(1.0_f32, BORDER))
            .rounding(10.0)
            .inner_margin(12.0)
            .show(ui, |ui| {
                egui::ScrollArea::vertical()
                    .stick_to_bottom(true)
                    .max_height(ui.available_height())
                    .show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        for l in logs {
                            ui.label(RichText::new(l).monospace().size(12.0).color(TEXT_MUTED));
                        }
                    });
            });
    }
}

fn metric_card(
    ui: &mut egui::Ui,
    header: &str,
    value: String,
    value_color: Color32,
    sub: String,
) {
    egui::Frame::none()
        .fill(BG_CARD)
        .stroke(Stroke::new(1.0_f32, BORDER))
        .rounding(Rounding::same(12.0))
        .inner_margin(12.0)
        .show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.label(RichText::new(header).size(10.0).strong().color(TEXT_SUBTLE));
            ui.add_space(3.0);
            ui.label(RichText::new(value).size(14.5).strong().color(value_color));
            ui.label(RichText::new(sub).size(11.0).color(TEXT_MUTED));
        });
}

fn section_card(ui: &mut egui::Ui, title: &str, add_contents: impl FnOnce(&mut egui::Ui)) {
    egui::Frame::none()
        .fill(BG_CARD)
        .stroke(Stroke::new(1.0_f32, BORDER))
        .rounding(12.0)
        .inner_margin(14.0)
        .show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.label(RichText::new(title).size(14.5).strong().color(TEXT_PRIMARY));
            ui.add_space(8.0);
            add_contents(ui);
        });
    ui.add_space(10.0);
}

fn labeled_edit(ui: &mut egui::Ui, label: &str, val: &mut String) {
    ui.horizontal(|ui| {
        ui.label(RichText::new(label).size(12.5).color(TEXT_MUTED));
        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
            ui.add_sized([290.0, 26.0], egui::TextEdit::singleline(val));
        });
    });
    ui.add_space(3.0);
}

fn format_elapsed(start_sec: Option<u64>) -> String {
    let Some(st) = start_sec else {
        return "00:00".into();
    };
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    let diff = now.saturating_sub(st);
    let h = diff / 3600;
    let m = (diff % 3600) / 60;
    let s = diff % 60;
    if h > 0 {
        format!("{:02}:{:02}:{:02}", h, m, s)
    } else {
        format!("{:02}:{:02}", m, s)
    }
}
