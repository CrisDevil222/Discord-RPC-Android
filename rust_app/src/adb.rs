use crate::config::base_dir;
use once_cell::sync::Lazy;
use regex::Regex;
use std::collections::{HashMap, HashSet};
use std::env;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Debug, Clone)]
pub struct BgrImage {
    pub width: u32,
    pub height: u32,
    pub data: Vec<u8>, // Row-major B, G, R bytes (width * height * 3)
}

impl BgrImage {
    pub fn is_empty(&self) -> bool {
        self.width == 0 || self.height == 0 || self.data.len() < (self.width * self.height * 3) as usize
    }

    pub fn is_landscape(&self) -> bool {
        !self.is_empty() && self.width > self.height
    }

    pub fn from_rgba_bytes(width: u32, height: u32, rgba: &[u8], bgra_order: bool) -> Self {
        let px_count = (width * height) as usize;
        let mut bgr = Vec::with_capacity(px_count * 3);
        for chunk in rgba.chunks_exact(4).take(px_count) {
            if bgra_order {
                bgr.push(chunk[0]);
                bgr.push(chunk[1]);
                bgr.push(chunk[2]);
            } else {
                bgr.push(chunk[2]);
                bgr.push(chunk[1]);
                bgr.push(chunk[0]);
            }
        }
        Self {
            width,
            height,
            data: bgr,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AdbDevice {
    pub serial: String,
    pub state: String,
    pub model: String,
}

#[allow(dead_code)]
#[derive(Debug, Clone)]
pub struct DeviceSnapshot {
    pub serial: String,
    pub is_screen_on: bool,
    pub foreground_package: Option<String>,
    pub foreground_activity: Option<String>,
    pub battery_level: Option<u8>,
    pub device_model: String,
}

static DEVICE_LINE_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"^(\S+)\s+(device|unauthorized|offline|authorizing)\b(.*)$").unwrap());
static MODEL_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"\bmodel:([^\s]+)").unwrap());
static ACTIVITY_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"([A-Za-z0-9_$.]+)/([A-Za-z0-9_$.]+)").unwrap());
static MDNS_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"_adb-tls-connect\._tcp\s+([0-9.]+:\d+)").unwrap());
static BATTERY_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"(?m)^\s*level:\s*(\d+)\s*$").unwrap());
static GAME_NO_INT_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"No intervention found for package\s+([A-Za-z0-9_.]+)").unwrap());
static GAME_MANAGED_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\[Name:([A-Za-z0-9_.]+)\s+Modes:").unwrap());

pub fn find_adb_executable(configured_path: &str) -> Result<String, String> {
    if !configured_path.trim().is_empty() && Path::new(configured_path.trim()).is_file() {
        return Ok(configured_path.trim().to_string());
    }

    if let Ok(path_var) = env::var("PATH") {
        for dir in env::split_paths(&path_var) {
            let cand = dir.join("adb.exe");
            if cand.is_file() {
                return Ok(cand.to_string_lossy().to_string());
            }
        }
    }

    let base = base_dir();
    let local_app = env::var("LOCALAPPDATA").unwrap_or_default();
    let user_prof = env::var("USERPROFILE").unwrap_or_default();
    let candidates = [
        base.join("adb.exe"),
        base.join("platform-tools").join("adb.exe"),
        PathBuf::from(&local_app)
            .join("Android")
            .join("Sdk")
            .join("platform-tools")
            .join("adb.exe"),
        PathBuf::from(&user_prof)
            .join("Downloads")
            .join("platform-tools-latest-windows")
            .join("platform-tools")
            .join("adb.exe"),
        PathBuf::from(r"C:\platform-tools\adb.exe"),
    ];
    for c in candidates {
        if c.is_file() {
            return Ok(c.to_string_lossy().to_string());
        }
    }

    Err("adb.exe not found. Please install Android Platform Tools or set 'adb_path' in config.json.".into())
}

pub fn parse_adb_devices(output: &str) -> Vec<AdbDevice> {
    let mut devices = Vec::new();
    for raw in output.lines() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with("List of devices") || line.starts_with('*') {
            continue;
        }
        if let Some(caps) = DEVICE_LINE_RE.captures(line) {
            let serial = caps[1].to_string();
            let state = caps[2].to_string();
            let extra = &caps[3];
            let model = MODEL_RE
                .captures(extra)
                .map(|m| m[1].to_string())
                .unwrap_or_default();
            devices.push(AdbDevice {
                serial,
                state,
                model,
            });
        }
    }
    devices
}

pub fn parse_mdns_services(output: &str) -> Vec<String> {
    MDNS_RE
        .captures_iter(output)
        .map(|c| c[1].to_string())
        .collect()
}

pub fn parse_foreground_activity(
    activities_output: &str,
    window_output: &str,
) -> (Option<String>, Option<String>) {
    for marker in ["topResumedActivity", "ResumedActivity", "mResumedActivity"] {
        for line in activities_output.lines() {
            if line.contains(marker) && line.contains('/') {
                if let Some(caps) = ACTIVITY_RE.captures(line) {
                    return (Some(caps[1].to_string()), Some(caps[2].to_string()));
                }
            }
        }
    }
    for marker in ["mCurrentFocus", "mFocusedApp"] {
        for line in window_output.lines() {
            if line.contains(marker) && line.contains('/') && !line.contains("Window{null") {
                if let Some(caps) = ACTIVITY_RE.captures(line) {
                    return (Some(caps[1].to_string()), Some(caps[2].to_string()));
                }
            }
        }
    }
    (None, None)
}

pub fn parse_screen_awake(power_output: &str) -> bool {
    if power_output.trim().is_empty() {
        return true;
    }
    if power_output.contains("mWakefulness=Asleep")
        || power_output.contains("mWakefulness=Dozing")
        || power_output.contains("Display Power: state=OFF")
        || power_output.contains("Display Power: state=DOZE")
    {
        return false;
    }
    if power_output.contains("mHoldingDisplaySuspendBlocker=false")
        && !power_output.contains("mWakefulness=Awake")
    {
        return false;
    }
    true
}

pub fn parse_battery_level(battery_output: &str) -> Option<u8> {
    BATTERY_RE
        .captures(battery_output)
        .and_then(|c| c[1].parse::<u8>().ok())
}

pub fn parse_dumpsys_game(game_output: &str) -> HashSet<String> {
    let mut set = HashSet::new();
    for c in GAME_NO_INT_RE.captures_iter(game_output) {
        set.insert(c[1].to_string());
    }
    for c in GAME_MANAGED_RE.captures_iter(game_output) {
        set.insert(c[1].to_string());
    }
    set
}

pub struct AdbClient {
    pub adb_path: String,
    pub connection_mode: String,
    pub phone_ip: String,
    pub phone_port: u16,
    pub active_serial: Option<String>,
    pub device_model: String,
}

impl AdbClient {
    pub fn new(
        adb_path: &str,
        connection_mode: &str,
        phone_ip: &str,
        phone_port: u16,
    ) -> Result<Self, String> {
        let resolved = find_adb_executable(adb_path)?;
        // Pre-start ADB daemon with NUL stdio so `adb fork-server` never inherits a piped stdout handle
        if let Ok(mut srv) = Command::new(&resolved)
            .arg("start-server")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW)
            .spawn()
        {
            let t0 = Instant::now();
            while t0.elapsed() < Duration::from_secs(5) {
                if srv.try_wait().ok().flatten().is_some() {
                    break;
                }
                std::thread::sleep(Duration::from_millis(25));
            }
        }
        Ok(Self {
            adb_path: resolved,
            connection_mode: connection_mode.trim().to_lowercase(),
            phone_ip: phone_ip.trim().to_string(),
            phone_port,
            active_serial: None,
            device_model: String::new(),
        })
    }

    fn run_adb(&self, args: &[&str], timeout: Duration) -> Option<(i32, Vec<u8>)> {
        let mut child = Command::new(&self.adb_path)
            .args(args)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW)
            .spawn()
            .ok()?;

        // Drain stdout in chunks into a shared buffer so large outputs (screencap PNG) never fill OS pipe buffer,
        // AND if `adb fork-server` ever inherits the pipe write handle, we never hang waiting for EOF after child exits.
        let mut stdout_pipe = child.stdout.take()?;
        let shared_buf = std::sync::Arc::new(std::sync::Mutex::new(Vec::new()));
        let buf_clone = std::sync::Arc::clone(&shared_buf);
        let (done_tx, done_rx) = std::sync::mpsc::sync_channel::<()>(1);
        std::thread::spawn(move || {
            let mut chunk = [0u8; 16384];
            loop {
                match std::io::Read::read(&mut stdout_pipe, &mut chunk) {
                    Ok(0) | Err(_) => break,
                    Ok(n) => {
                        if let Ok(mut g) = buf_clone.lock() {
                            g.extend_from_slice(&chunk[..n]);
                        }
                    }
                }
            }
            let _ = done_tx.send(());
        });

        let start = Instant::now();
        loop {
            match child.try_wait() {
                Ok(Some(status)) => {
                    let _ = done_rx.recv_timeout(Duration::from_millis(200));
                    let out = shared_buf
                        .lock()
                        .map(|mut g| std::mem::take(&mut *g))
                        .unwrap_or_default();
                    return Some((status.code().unwrap_or(-1), out));
                }
                Ok(None) => {
                    if start.elapsed() >= timeout {
                        let _ = child.kill();
                        let _ = child.wait();
                        return None;
                    }
                    std::thread::sleep(Duration::from_millis(20));
                }
                Err(_) => return None,
            }
        }
    }

    fn connect_endpoint(&self, endpoint: &str) -> bool {
        let Some((code, out)) = self.run_adb(&["connect", endpoint], Duration::from_secs(5)) else {
            return false;
        };
        if code != 0 {
            return false;
        }
        let text = String::from_utf8_lossy(&out).to_lowercase();
        (text.contains("connected to") || text.contains("already connected"))
            && !text.contains("cannot")
            && !text.contains("failed")
    }

    pub fn ensure_connected(&mut self) -> Result<Option<String>, String> {
        let Some((code, out)) = self.run_adb(&["devices", "-l"], Duration::from_secs(8)) else {
            self.active_serial = None;
            return Ok(None);
        };
        if code != 0 {
            self.active_serial = None;
            return Ok(None);
        }

        let devices = parse_adb_devices(&String::from_utf8_lossy(&out));
        let ready: Vec<&AdbDevice> = devices.iter().filter(|d| d.state == "device").collect();
        if !ready.is_empty() {
            let chosen = match self.connection_mode.as_str() {
                "usb" => ready.iter().copied().find(|d| !d.serial.contains(':')),
                "wifi" => ready.iter().copied().find(|d| d.serial.contains(':')),
                _ => ready
                    .iter()
                    .copied()
                    .find(|d| !d.serial.contains(':'))
                    .or_else(|| ready.first().copied()),
            };
            if let Some(dev) = chosen {
                self.active_serial = Some(dev.serial.clone());
                if !dev.model.is_empty() {
                    self.device_model = dev.model.replace('_', " ");
                }
                return Ok(self.active_serial.clone());
            }
        }

        if let Some(unauth) = devices
            .iter()
            .find(|d| d.state == "unauthorized" || d.state == "authorizing")
        {
            self.active_serial = None;
            return Err(format!(
                "Device {} is unauthorized. Please accept the USB Debugging prompt on your phone.",
                unauth.serial
            ));
        }

        if self.connection_mode == "usb" {
            self.active_serial = None;
            return Ok(None);
        }

        if let Some((_, mdns_out)) = self.run_adb(&["mdns", "services"], Duration::from_secs(3)) {
            for ep in parse_mdns_services(&String::from_utf8_lossy(&mdns_out)) {
                if self.connect_endpoint(&ep) {
                    self.active_serial = Some(ep.clone());
                    self.refresh_device_model();
                    return Ok(Some(ep));
                }
            }
        }

        if !self.phone_ip.is_empty() && self.phone_ip != "YOUR-PHONE-IP" {
            let ep = format!("{}:{}", self.phone_ip, self.phone_port);
            if self.connect_endpoint(&ep) {
                self.active_serial = Some(ep.clone());
                self.refresh_device_model();
                return Ok(Some(ep));
            }
        }

        self.active_serial = None;
        Ok(None)
    }

    fn refresh_device_model(&mut self) {
        if !self.device_model.is_empty() {
            return;
        }
        let Some(serial) = self.active_serial.clone() else {
            return;
        };
        if let Some((0, out)) = self.run_adb(
            &["-s", &serial, "shell", "getprop ro.product.model"],
            Duration::from_secs(3),
        ) {
            let m = String::from_utf8_lossy(&out).trim().to_string();
            if !m.is_empty() {
                self.device_model = m;
            }
        }
    }

    pub fn get_device_snapshot(&mut self) -> Result<Option<DeviceSnapshot>, String> {
        let serial = match self.active_serial.clone() {
            Some(s) => s,
            None => match self.ensure_connected()? {
                Some(s) => s,
                None => return Ok(None),
            },
        };

        let shell_cmd = concat!(
            "echo '===PWR==='; ",
            "dumpsys power | grep -E 'mWakefulness=|Display Power:|mHoldingDisplaySuspendBlocker='; ",
            "echo '===ACT==='; ",
            "dumpsys activity activities | grep -E 'topResumedActivity|ResumedActivity|mResumedActivity'; ",
            "echo '===BAT==='; ",
            "dumpsys battery | grep 'level:'; ",
            "echo '===END==='"
        );

        let Some((code, out)) =
            self.run_adb(&["-s", &serial, "shell", shell_cmd], Duration::from_secs(6))
        else {
            self.active_serial = None;
            return Ok(None);
        };
        if code != 0 {
            self.active_serial = None;
            return Ok(None);
        }

        let text = String::from_utf8_lossy(&out);
        let sections = split_sections(&text);
        let is_screen_on = parse_screen_awake(sections.get("PWR").map(|s| s.as_str()).unwrap_or(""));
        let (mut pkg, mut act) =
            parse_foreground_activity(sections.get("ACT").map(|s| s.as_str()).unwrap_or(""), "");

        if pkg.is_none() && is_screen_on {
            if let Some((0, win_out)) = self.run_adb(
                &[
                    "-s",
                    &serial,
                    "shell",
                    "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'",
                ],
                Duration::from_secs(5),
            ) {
                let win_text = String::from_utf8_lossy(&win_out);
                let fallback = parse_foreground_activity("", &win_text);
                pkg = fallback.0;
                act = fallback.1;
            }
        }

        let battery =
            parse_battery_level(sections.get("BAT").map(|s| s.as_str()).unwrap_or(""));

        Ok(Some(DeviceSnapshot {
            serial,
            is_screen_on,
            foreground_package: pkg,
            foreground_activity: act,
            battery_level: battery,
            device_model: self.device_model.clone(),
        }))
    }

    pub fn get_installed_game_packages(&mut self) -> HashSet<String> {
        let serial = match self.active_serial.clone() {
            Some(s) => Some(s),
            None => self.ensure_connected().ok().flatten(),
        };
        let Some(s) = serial else {
            return HashSet::new();
        };
        let Some((0, out)) =
            self.run_adb(&["-s", &s, "shell", "dumpsys game"], Duration::from_secs(6))
        else {
            return HashSet::new();
        };
        parse_dumpsys_game(&String::from_utf8_lossy(&out))
    }

    pub fn capture_screen_bgr(&mut self) -> Option<BgrImage> {
        let serial = match self.active_serial.clone() {
            Some(s) => s,
            None => self.ensure_connected().ok().flatten()?,
        };
        let (code, out) = self.run_adb(
            &["-s", &serial, "exec-out", "screencap", "-p"],
            Duration::from_secs(8),
        )?;
        if code != 0 || out.is_empty() {
            return None;
        }
        let img = image::load_from_memory(&out).ok()?.to_rgba8();
        let (w, h) = img.dimensions();
        Some(BgrImage::from_rgba_bytes(w, h, img.as_raw(), false))
    }
}

fn split_sections(text: &str) -> HashMap<String, String> {
    let mut map: HashMap<String, Vec<&str>> = HashMap::new();
    let mut current = "DEFAULT".to_string();
    for line in text.lines() {
        let s = line.trim();
        if s.starts_with("===") && s.ends_with("===") && s.len() > 6 {
            current = s.trim_matches('=').to_string();
            map.entry(current.clone()).or_default();
        } else {
            map.entry(current.clone()).or_default().push(line);
        }
    }
    map.into_iter()
        .map(|(k, v)| (k, v.join("\n")))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_adb_parsers() {
        let raw = "List of devices attached\n192.168.100.71:38805 device product:PD2426 model:V2426A\n";
        let devs = parse_adb_devices(raw);
        assert_eq!(devs.len(), 1);
        assert_eq!(devs[0].model, "V2426A");

        let act = "  topResumedActivity=ActivityRecord{123 u0 com.vng.pubgmobile/com.epicgames.ue4.SplashActivity t8}";
        let (pkg, _) = parse_foreground_activity(act, "");
        assert_eq!(pkg.as_deref(), Some("com.vng.pubgmobile"));
        assert_eq!(parse_battery_level("  level: 88\n"), Some(88));
        assert!(!parse_screen_awake("mWakefulness=Asleep"));
    }
}
