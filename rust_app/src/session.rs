use crate::adb::{AdbClient, DeviceSnapshot};
use crate::config::AppConfig;
use crate::i18n::translate_playing_state;
use crate::metadata::{GameMetadata, MetadataResolver};
use crate::ocr::{
    compute_frame_signature, frames_changed, normalize_frame_for_vision, VisionEngine,
};
use crate::presence::{PresenceManager, PresenceUpdateArgs};
use crate::pubg_detector::{PresenceOutput, PubgMobileDetector};
use crate::screen_grabber::ScreenGrabber;
use std::collections::HashSet;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

#[allow(dead_code)]
#[derive(Debug, Clone, Default)]
pub struct SessionStatePayload {
    pub adb_connected: bool,
    pub serial: String,
    pub connection_kind: String,
    pub device_model: String,
    pub battery: Option<u8>,
    pub screen_on: bool,
    pub foreground_package: String,
    pub active_package: String,
    pub active_game: String,
    pub detector: String,
    pub icon_url: String,
    pub details: String,
    pub state: String,
    pub session_start_sec: Option<u64>,
    pub discord_connected: bool,
    pub capture_source: String,
    pub perf_preset: String,
    pub settled_in_match: bool,
    pub error: String,
}

fn unix_now_f64() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs_f64()
}

pub struct RpcSessionController {
    pub config: AppConfig,
    pub adb: AdbClient,
    pub resolver: MetadataResolver,
    pub presence: PresenceManager,
    pub vision: Option<VisionEngine>,
    pub screen_grabber: ScreenGrabber,

    active_package: Option<String>,
    active_meta: Option<GameMetadata>,
    pubg_detector: Option<PubgMobileDetector>,
    session_start_ts: Option<f64>,
    away_since_ts: Option<f64>,
    last_vision_ts: f64,
    last_ocr_ts: f64,
    last_frame_sig: Option<Vec<u8>>,
    last_logged_pkg: String,
    last_logged_state: String,
    known_games: HashSet<String>,
    last_games_refresh_ts: f64,
    last_device_active: bool,
}

impl RpcSessionController {
    pub fn new(
        config: AppConfig,
        adb: AdbClient,
        resolver: MetadataResolver,
        presence: PresenceManager,
        vision: Option<VisionEngine>,
        screen_grabber: ScreenGrabber,
    ) -> Self {
        Self {
            config,
            adb,
            resolver,
            presence,
            vision,
            screen_grabber,
            active_package: None,
            active_meta: None,
            pubg_detector: None,
            session_start_ts: None,
            away_since_ts: None,
            last_vision_ts: 0.0,
            last_ocr_ts: 0.0,
            last_frame_sig: None,
            last_logged_pkg: String::new(),
            last_logged_state: String::new(),
            known_games: HashSet::new(),
            last_games_refresh_ts: 0.0,
            last_device_active: false,
        }
    }

    pub fn recommended_sleep(&self) -> Duration {
        let sec = if !self.last_device_active {
            self.config
                .check_interval_sec
                .max(self.config.performance.idle_check_interval_sec)
        } else {
            self.config.check_interval_sec
        };
        Duration::from_secs_f64(sec.max(0.5))
    }

    #[allow(dead_code)]
    pub fn set_language(&mut self, lang: &str) {
        self.config.language = lang.to_string();
        if let Some(det) = self.pubg_detector.as_mut() {
            det.language = lang.to_string();
        }
    }

    fn refresh_known_games(&mut self, now: f64) {
        if (now - self.last_games_refresh_ts) < 60.0 {
            return;
        }
        let games = self.adb.get_installed_game_packages();
        if !games.is_empty() {
            self.known_games = games;
        }
        self.last_games_refresh_ts = now;
    }

    fn clear_session(&mut self, reason: &str, mut log: impl FnMut(String)) {
        if self.active_package.is_some() {
            log(format!("[RPC] Cleared presence ({}).", reason));
        }
        if let Some(det) = self.pubg_detector.as_mut() {
            det.reset();
        }
        self.screen_grabber.stop_managed(&mut log);
        self.presence.clear();
        self.active_package = None;
        self.active_meta = None;
        self.pubg_detector = None;
        self.session_start_ts = None;
        self.away_since_ts = None;
        self.last_frame_sig = None;
        self.last_ocr_ts = 0.0;
        self.last_logged_state.clear();
    }

    fn handle_away(&mut self, now: f64, reason: &str, mut log: impl FnMut(String)) {
        if self.active_package.is_none() {
            return;
        }
        let Some(away_start) = self.away_since_ts else {
            self.away_since_ts = Some(now);
            return;
        };
        if (now - away_start) >= self.config.grace_period_sec.min(6.0) {
            self.screen_grabber.stop_managed(&mut log);
        }
        if (now - away_start) >= self.config.grace_period_sec {
            self.clear_session(reason, log);
        }
    }

    fn format_device_tag(&self, snap: &DeviceSnapshot) -> String {
        let mut parts = Vec::new();
        if self.config.display.show_device_info && !snap.device_model.is_empty() {
            parts.push(snap.device_model.clone());
        }
        if self.config.display.show_battery {
            if let Some(b) = snap.battery_level {
                parts.push(format!("{}%", b));
            }
        }
        parts.join(" • ")
    }

    pub fn tick(&mut self, mut log: impl FnMut(String)) -> SessionStatePayload {
        let ts = unix_now_f64();

        let snapshot = match self.adb.get_device_snapshot() {
            Ok(Some(s)) => s,
            Ok(None) => {
                self.last_device_active = false;
                self.handle_away(ts, "ADB disconnected", &mut log);
                return self.build_state_payload(None, "", "", "", "");
            }
            Err(err) => {
                log(format!("[!] {}", err));
                self.handle_away(ts, "ADB unauthorized", &mut log);
                return self.build_state_payload(None, "", "", "", &err);
            }
        };

        if !snapshot.is_screen_on || snapshot.foreground_package.is_none() {
            self.last_device_active = false;
            self.handle_away(ts, "screen off", &mut log);
            return self.build_state_payload(Some(&snapshot), "", "", "", "");
        }

        self.last_device_active = true;
        let pkg = snapshot.foreground_package.clone().unwrap_or_default();
        if pkg != self.last_logged_pkg {
            log(format!("[System] Foreground app: {}", pkg));
            self.last_logged_pkg = pkg.clone();
        }

        if self.config.ignore_packages.iter().any(|p| p == &pkg) {
            return self.build_state_payload(Some(&snapshot), "", "", "", "");
        }

        self.refresh_known_games(ts);
        let meta = self.resolver.resolve(&pkg, &self.known_games);
        if !meta.is_game {
            self.handle_away(ts, &format!("switched to {}", pkg), &mut log);
            return self.build_state_payload(Some(&snapshot), "", "", "", "");
        }

        self.away_since_ts = None;

        if self.active_package.as_deref() != Some(pkg.as_str()) {
            let is_pubg = meta.detector == "pubg_mobile";
            if !is_pubg {
                self.screen_grabber.stop_managed(&mut log);
                self.pubg_detector = None;
            } else {
                self.pubg_detector = Some(PubgMobileDetector::new(&self.config.language));
            }
            self.active_package = Some(pkg.clone());
            self.active_meta = Some(meta.clone());
            self.session_start_ts = Some(ts);
            self.last_vision_ts = 0.0;
            self.last_ocr_ts = 0.0;
            self.last_frame_sig = None;
            self.last_logged_state.clear();
            let tag = if is_pubg { "pubg_mobile" } else { "generic" };
            log(format!("[+] Game detected: {} (detector={})", meta.name, tag));
        }

        let dev_tag = self.format_device_tag(&snapshot);
        let active_meta = self.active_meta.clone().unwrap_or(meta);

        let out = if let Some(det) = self.pubg_detector.as_mut() {
            let settled = det.is_settled_in_match();
            let eff_interval = if settled {
                self.config
                    .vision
                    .interval_sec
                    .max(self.config.performance.in_match_vision_interval_sec)
            } else {
                self.config.vision.interval_sec
            };

            let mut ocr_frame = None;
            if self.config.vision.enabled
                && self.vision.is_some()
                && (ts - self.last_vision_ts) >= eff_interval
            {
                let raw = self.screen_grabber.capture(&mut self.adb, &mut log);
                self.last_vision_ts = ts;
                if let Some(raw_img) = raw {
                    let target_w = self.config.vision.scrcpy.max_size.clamp(800, 1024);
                    let norm = normalize_frame_for_vision(&raw_img, target_w);
                    let sig = compute_frame_signature(&norm);
                    let rescan = if settled { 20.0 } else { 12.0 };
                    if self.last_frame_sig.is_none()
                        || frames_changed(self.last_frame_sig.as_deref(), sig.as_deref())
                        || (ts - self.last_ocr_ts) >= rescan
                    {
                        self.last_frame_sig = sig;
                        self.last_ocr_ts = ts;
                        ocr_frame = Some(norm);
                    }
                }
            }
            det.analyze(
                ocr_frame.as_ref(),
                self.vision.as_mut(),
                &active_meta,
                &dev_tag,
            )
        } else {
            let st = translate_playing_state(&self.config.language, &dev_tag);
            PresenceOutput {
                details: active_meta.name.clone(),
                state: st,
                large_image: active_meta.icon_url.clone(),
                large_text: active_meta.name.clone(),
                small_image: String::new(),
                small_text: dev_tag,
                large_url: active_meta.store_url.clone(),
                party_id: String::new(),
                party_size: None,
                reset_timer: false,
            }
        };

        if out.reset_timer && self.config.display.reset_timer_on_match {
            self.session_start_ts = Some(ts);
        }

        if out.state != self.last_logged_state {
            log(format!("[RPC] {} | {}", out.details, out.state));
            self.last_logged_state = out.state.clone();
        }

        let start_sec = self.session_start_ts.map(|v| v as u64);
        self.presence.update(PresenceUpdateArgs {
            client_id_override: &active_meta.client_id,
            name: "",
            details: &out.details,
            state: &out.state,
            large_image: &out.large_image,
            large_text: &out.large_text,
            small_image: &out.small_image,
            small_text: &out.small_text,
            large_url: &out.large_url,
            start_time_sec: start_sec,
            party_id: &out.party_id,
            party_size: out.party_size,
        });

        let icon = if !out.large_image.is_empty() {
            out.large_image.clone()
        } else {
            active_meta.icon_url.clone()
        };
        self.build_state_payload(Some(&snapshot), &out.details, &out.state, &icon, "")
    }

    pub fn shutdown(&mut self) {
        self.screen_grabber.close();
        self.presence.clear();
        self.presence.close();
    }

    fn build_state_payload(
        &self,
        snapshot: Option<&DeviceSnapshot>,
        details: &str,
        state: &str,
        icon_url: &str,
        error: &str,
    ) -> SessionStatePayload {
        let serial = snapshot
            .map(|s| s.serial.clone())
            .or_else(|| self.adb.active_serial.clone())
            .unwrap_or_default();
        let conn_kind = if serial.contains(':') {
            "Wi-Fi"
        } else if !serial.is_empty() {
            "USB"
        } else {
            ""
        }
        .to_string();

        let meta = self.active_meta.as_ref();
        SessionStatePayload {
            adb_connected: snapshot.is_some(),
            serial,
            connection_kind: conn_kind,
            device_model: snapshot
                .map(|s| s.device_model.clone())
                .unwrap_or_else(|| self.adb.device_model.clone()),
            battery: snapshot.and_then(|s| s.battery_level),
            screen_on: snapshot.map(|s| s.is_screen_on).unwrap_or(false),
            foreground_package: snapshot
                .and_then(|s| s.foreground_package.clone())
                .unwrap_or_default(),
            active_package: self.active_package.clone().unwrap_or_default(),
            active_game: meta.map(|m| m.name.clone()).unwrap_or_default(),
            detector: meta.map(|m| m.detector.clone()).unwrap_or_default(),
            icon_url: if !icon_url.is_empty() {
                icon_url.to_string()
            } else {
                meta.map(|m| m.icon_url.clone()).unwrap_or_default()
            },
            details: if !details.is_empty() {
                details.to_string()
            } else {
                meta.map(|m| m.name.clone()).unwrap_or_default()
            },
            state: if !state.is_empty() {
                state.to_string()
            } else {
                self.last_logged_state.clone()
            },
            session_start_sec: self.session_start_ts.map(|v| v as u64),
            discord_connected: self.presence.is_connected(),
            capture_source: if self.screen_grabber.last_source.is_empty() {
                "adb".into()
            } else {
                self.screen_grabber.last_source.clone()
            },
            perf_preset: self.config.performance.preset.clone(),
            settled_in_match: self
                .pubg_detector
                .as_ref()
                .map(|d| d.is_settled_in_match())
                .unwrap_or(false),
            error: error.to_string(),
        }
    }
}
