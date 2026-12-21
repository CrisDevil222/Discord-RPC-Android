use crate::i18n::normalize_language;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::SystemTime;

pub const DEFAULT_CLIENT_ID: &str = "1454094403076358187";
pub const CONFIG_SCHEMA_VERSION: u32 = 2;

pub const BUNDLED_GAMES_JSON: &str = include_str!("../../games.json");
pub const BUNDLED_CONFIG_EXAMPLE_JSON: &str = include_str!("../../config.example.json");
pub const BUNDLED_PUBG_PROFILE_JSON: &str = include_str!("../../profiles/pubg_mobile.json");

pub fn base_dir() -> PathBuf {
    if let Ok(exe) = env::current_exe() {
        if let Some(parent) = exe.parent() {
            // If running directly from `rust_app/target/release`, prefer workspace root when config.json lives there
            if parent.ends_with("target\\release") || parent.ends_with("target\\debug") {
                if let Some(ws) = parent.parent().and_then(|p| p.parent()).and_then(|p| p.parent()) {
                    if ws.join("games.json").is_file() {
                        return ws.to_path_buf();
                    }
                }
            }
            return parent.to_path_buf();
        }
    }
    env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct ScrcpyConfig {
    pub mode: String,
    pub path: String,
    pub window_title: String,
    pub auto_launch: bool,
    pub hidden: bool,
    pub max_size: u32,
    pub max_fps: u32,
    pub bitrate: String,
}

impl Default for ScrcpyConfig {
    fn default() -> Self {
        Self {
            mode: "auto".into(),
            path: String::new(),
            window_title: String::new(),
            auto_launch: true,
            hidden: true,
            max_size: 960,
            max_fps: 1,
            bitrate: "1M".into(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct VisionConfig {
    pub enabled: bool,
    pub interval_sec: f64,
    pub ocr_lang: String,
    pub save_debug_crops: bool,
    pub scrcpy: ScrcpyConfig,
}

impl Default for VisionConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            interval_sec: 2.5,
            ocr_lang: "vi".into(),
            save_debug_crops: false,
            scrcpy: ScrcpyConfig::default(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct PerformanceConfig {
    pub preset: String,
    pub ocr_threads: usize,
    pub in_match_vision_interval_sec: f64,
    pub idle_check_interval_sec: f64,
    pub low_priority_process: bool,
}

impl Default for PerformanceConfig {
    fn default() -> Self {
        Self {
            preset: "balanced".into(),
            ocr_threads: 2,
            in_match_vision_interval_sec: 6.0,
            idle_check_interval_sec: 4.0,
            low_priority_process: true,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct UpdateConfig {
    pub check_on_startup: bool,
    pub github_token: String,
}

impl Default for UpdateConfig {
    fn default() -> Self {
        Self {
            check_on_startup: true,
            github_token: String::new(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct DisplayConfig {
    pub status_display_type: String,
    pub show_device_info: bool,
    pub show_battery: bool,
    pub reset_timer_on_match: bool,
    pub fallback_image: String,
}

impl Default for DisplayConfig {
    fn default() -> Self {
        Self {
            status_display_type: "details".into(),
            show_device_info: false,
            show_battery: false,
            reset_timer_on_match: false,
            fallback_image: "default".into(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct AppConfig {
    pub config_version: u32,
    pub language: String,
    pub client_id: String,
    pub adb_path: String,
    pub connection_mode: String,
    pub phone_ip: String,
    pub phone_port: u16,
    pub check_interval_sec: f64,
    pub grace_period_sec: f64,
    pub auto_detect_games: bool,
    pub auto_start_rpc: bool,
    pub start_with_windows: bool,
    pub start_minimized: bool,
    pub play_store_country: String,
    pub play_store_lang: String,
    pub vision: VisionConfig,
    pub performance: PerformanceConfig,
    pub updates: UpdateConfig,
    pub display: DisplayConfig,
    pub ignore_packages: Vec<String>,
    pub home_packages: Vec<String>,
}

impl Default for AppConfig {
    fn default() -> Self {
        Self {
            config_version: CONFIG_SCHEMA_VERSION,
            language: "en".into(),
            client_id: DEFAULT_CLIENT_ID.into(),
            adb_path: String::new(),
            connection_mode: "auto".into(),
            phone_ip: String::new(),
            phone_port: 5555,
            check_interval_sec: 2.0,
            grace_period_sec: 45.0,
            auto_detect_games: true,
            auto_start_rpc: true,
            start_with_windows: false,
            start_minimized: false,
            play_store_country: "vn".into(),
            play_store_lang: "vi".into(),
            vision: VisionConfig::default(),
            performance: PerformanceConfig::default(),
            updates: UpdateConfig::default(),
            display: DisplayConfig::default(),
            ignore_packages: vec![
                "com.android.systemui".into(),
                "com.android.permissioncontroller".into(),
                "com.google.android.permissioncontroller".into(),
                "com.vng.inputmethod.labankey".into(),
                "com.google.android.inputmethod.latin".into(),
                "com.vivo.gamewatch".into(),
                "com.vivo.gamecube".into(),
                "com.vivo.smartmultiwindow".into(),
                "com.vivo.floatingball".into(),
                "com.facebook.orca".into(),
            ],
            home_packages: vec![
                "com.bbk.launcher2".into(),
                "com.android.launcher".into(),
                "com.android.launcher3".into(),
                "com.google.android.apps.nexuslauncher".into(),
                "com.miui.home".into(),
                "com.sec.android.app.launcher".into(),
            ],
        }
    }
}

impl AppConfig {
    pub fn is_client_id_configured(&self) -> bool {
        let trimmed = self.client_id.trim();
        !trimmed.is_empty() && trimmed != "YOUR-CLIENT-ID"
    }
}

pub fn apply_performance_preset(cfg: &mut AppConfig, preset_name: &str) {
    match preset_name.trim().to_lowercase().as_str() {
        "eco" => {
            cfg.performance.preset = "eco".into();
            cfg.performance.ocr_threads = 1;
            cfg.performance.in_match_vision_interval_sec = 8.0;
            cfg.performance.idle_check_interval_sec = 5.0;
            cfg.performance.low_priority_process = true;
            cfg.check_interval_sec = 2.5;
            cfg.vision.interval_sec = 4.0;
            cfg.vision.scrcpy.max_size = 800;
            cfg.vision.scrcpy.max_fps = 1;
            cfg.vision.scrcpy.bitrate = "1M".into();
        }
        "fast" => {
            cfg.performance.preset = "fast".into();
            cfg.performance.ocr_threads = 3;
            cfg.performance.in_match_vision_interval_sec = 3.5;
            cfg.performance.idle_check_interval_sec = 3.0;
            cfg.performance.low_priority_process = true;
            cfg.check_interval_sec = 1.5;
            cfg.vision.interval_sec = 1.5;
            cfg.vision.scrcpy.max_size = 1024;
            cfg.vision.scrcpy.max_fps = 2;
            cfg.vision.scrcpy.bitrate = "2M".into();
        }
        _ => {
            cfg.performance.preset = "balanced".into();
            cfg.performance.ocr_threads = 2;
            cfg.performance.in_match_vision_interval_sec = 6.0;
            cfg.performance.idle_check_interval_sec = 4.0;
            cfg.performance.low_priority_process = true;
            cfg.check_interval_sec = 2.0;
            cfg.vision.interval_sec = 2.5;
            cfg.vision.scrcpy.max_size = 960;
            cfg.vision.scrcpy.max_fps = 1;
            cfg.vision.scrcpy.bitrate = "1M".into();
        }
    }
}

pub fn ensure_user_config_exists(custom_path: Option<&Path>) -> PathBuf {
    let target = custom_path
        .map(|p| p.to_path_buf())
        .unwrap_or_else(|| base_dir().join("config.json"));
    if !target.exists() {
        let _ = fs::write(&target, BUNDLED_CONFIG_EXAMPLE_JSON);
    }
    target
}

pub fn load_config(custom_path: Option<&Path>) -> AppConfig {
    let target = custom_path
        .map(|p| p.to_path_buf())
        .unwrap_or_else(|| base_dir().join("config.json"));
    let raw_str = if target.is_file() {
        fs::read_to_string(&target).unwrap_or_else(|_| BUNDLED_CONFIG_EXAMPLE_JSON.to_string())
    } else {
        BUNDLED_CONFIG_EXAMPLE_JSON.to_string()
    };

    let raw_val: serde_json::Value = serde_json::from_str(&raw_str).unwrap_or_default();
    let file_ver = raw_val
        .get("config_version")
        .and_then(|v| v.as_u64())
        .unwrap_or(1) as u32;

    let mut cfg: AppConfig = serde_json::from_str(&raw_str).unwrap_or_default();
    cfg.language = normalize_language(&cfg.language).to_string();
    if cfg.client_id.trim().is_empty() || cfg.client_id.trim() == "YOUR-CLIENT-ID" {
        cfg.client_id = DEFAULT_CLIENT_ID.to_string();
    }
    if let Ok(env_id) = env::var("DISCORD_CLIENT_ID") {
        if !env_id.trim().is_empty() {
            cfg.client_id = env_id.trim().to_string();
        }
    }
    cfg.performance.ocr_threads = cfg.performance.ocr_threads.clamp(1, 4);
    if file_ver < CONFIG_SCHEMA_VERSION {
        cfg.display.show_device_info = false;
        cfg.display.show_battery = false;
    }
    cfg.config_version = CONFIG_SCHEMA_VERSION;
    cfg
}

pub fn save_config(cfg: &AppConfig, custom_path: Option<&Path>) -> Result<PathBuf, String> {
    let target = custom_path
        .map(|p| p.to_path_buf())
        .unwrap_or_else(|| base_dir().join("config.json"));
    if let Some(parent) = target.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let mut normalized = cfg.clone();
    normalized.config_version = CONFIG_SCHEMA_VERSION;
    normalized.language = normalize_language(&normalized.language).to_string();
    if normalized.client_id.trim().is_empty() {
        normalized.client_id = DEFAULT_CLIENT_ID.to_string();
    }
    normalized.performance.ocr_threads = normalized.performance.ocr_threads.clamp(1, 4);

    let json = serde_json::to_string_pretty(&normalized).map_err(|e| e.to_string())?;
    fs::write(&target, json).map_err(|e| e.to_string())?;
    Ok(target)
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
pub struct GameEntry {
    pub name: String,
    pub detector: String,
    pub profile: String,
    pub image: String,
    pub play_store_id: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub client_id: String,
}

pub struct GameRegistry {
    path: PathBuf,
    last_mtime: Option<SystemTime>,
    games: HashMap<String, GameEntry>,
}

impl GameRegistry {
    pub fn new(custom_path: Option<PathBuf>) -> Self {
        let path = custom_path.unwrap_or_else(|| base_dir().join("games.json"));
        let mut reg = Self {
            path,
            last_mtime: None,
            games: HashMap::new(),
        };
        reg.reload_if_changed();
        reg
    }

    pub fn reload_if_changed(&mut self) -> bool {
        if self.path.is_file() {
            let mtime = fs::metadata(&self.path).and_then(|m| m.modified()).ok();
            if mtime.is_some() && mtime == self.last_mtime && !self.games.is_empty() {
                return false;
            }
            if let Ok(content) = fs::read_to_string(&self.path) {
                if let Ok(parsed) = serde_json::from_str::<HashMap<String, GameEntry>>(&content) {
                    self.games = parsed;
                    self.last_mtime = mtime;
                    return true;
                }
            }
        }
        if self.games.is_empty() {
            if let Ok(parsed) = serde_json::from_str::<HashMap<String, GameEntry>>(BUNDLED_GAMES_JSON) {
                self.games = parsed;
                return true;
            }
        }
        false
    }

    pub fn get(&mut self, pkg: &str) -> Option<GameEntry> {
        self.reload_if_changed();
        self.games.get(pkg).cloned()
    }

    pub fn all_packages(&mut self) -> HashMap<String, GameEntry> {
        self.reload_if_changed();
        self.games.clone()
    }
}
