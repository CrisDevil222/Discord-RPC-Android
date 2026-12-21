use crate::adb::{AdbClient, BgrImage};
use crate::config::base_dir;
use std::collections::HashSet;
use std::env;
use std::ffi::c_void;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicU32, Ordering};
use std::time::{Duration, Instant};
use windows_sys::Win32::Foundation::{BOOL, CloseHandle, HWND, LPARAM, RECT, TRUE};
use windows_sys::Win32::Graphics::Gdi::{
    BITMAPINFO, BITMAPINFOHEADER, BI_RGB, CreateCompatibleBitmap, CreateCompatibleDC,
    DIB_RGB_COLORS, DeleteDC, DeleteObject, GetDIBits, GetWindowDC, HDC, ReleaseDC, SelectObject,
};
use windows_sys::Win32::System::Threading::{
    OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_TERMINATE,
    QueryFullProcessImageNameW, TerminateProcess,
};
use windows_sys::Win32::UI::WindowsAndMessaging::{
    EnumWindows, GWL_EXSTYLE, GetClassNameW, GetClientRect, GetSystemMetrics, GetWindowLongW,
    GetWindowTextLengthW, GetWindowTextW, GetWindowThreadProcessId, HWND_BOTTOM, IsIconic,
    IsWindow, IsWindowVisible, SM_CXVIRTUALSCREEN, SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN,
    SWP_FRAMECHANGED, SWP_NOACTIVATE, SWP_NOSIZE, SetWindowLongW, SetWindowPos, WS_EX_APPWINDOW,
    WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW,
};

#[link(name = "user32")]
extern "system" {
    fn PrintWindow(hwnd: HWND, hdcblt: HDC, nflags: u32) -> BOOL;
}

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const BELOW_NORMAL_PRIORITY_CLASS: u32 = 0x0000_4000;
const PW_CLIENTONLY: u32 = 0x0000_0001;
const PW_RENDERFULLCONTENT: u32 = 0x0000_0002;
const HIDDEN_WINDOW_TITLE: &str = "_DiscordRPC_ScreenGrab";
static MANAGED_SCRCPY_PID: AtomicU32 = AtomicU32::new(0);

pub fn kill_any_managed_scrcpy() {
    let pid = MANAGED_SCRCPY_PID.swap(0, Ordering::SeqCst);
    if pid != 0 {
        unsafe {
            let handle = OpenProcess(PROCESS_TERMINATE, 0, pid);
            if !handle.is_null() {
                let _ = TerminateProcess(handle, 0);
                let _ = CloseHandle(handle);
            }
        }
    }
}

pub fn find_scrcpy_executable(configured_path: &str) -> Option<String> {
    if !configured_path.trim().is_empty() && Path::new(configured_path.trim()).is_file() {
        return Some(configured_path.trim().to_string());
    }

    let base = base_dir();
    for local in [base.join("scrcpy.exe"), base.join("scrcpy").join("scrcpy.exe")] {
        if local.is_file() {
            return Some(local.to_string_lossy().to_string());
        }
    }

    if let Ok(path_var) = env::var("PATH") {
        for dir in env::split_paths(&path_var) {
            let cand = dir.join("scrcpy.exe");
            if cand.is_file() {
                return Some(cand.to_string_lossy().to_string());
            }
        }
    }

    if let Ok(user_prof) = env::var("USERPROFILE") {
        let dl = PathBuf::from(user_prof).join("Downloads");
        if dl.is_dir() {
            if let Ok(entries) = std::fs::read_dir(&dl) {
                let mut folders: Vec<PathBuf> = entries
                    .flatten()
                    .map(|e| e.path())
                    .filter(|p| {
                        p.file_name()
                            .map(|n| n.to_string_lossy().to_lowercase().starts_with("scrcpy"))
                            .unwrap_or(false)
                    })
                    .collect();
                folders.sort();
                folders.reverse();
                for f in folders {
                    if f.is_file() && f.extension().map(|e| e == "exe").unwrap_or(false) {
                        return Some(f.to_string_lossy().to_string());
                    }
                    if let Some(found) = find_scrcpy_in_dir(&f, 2) {
                        return Some(found.to_string_lossy().to_string());
                    }
                }
            }
        }
    }
    None
}

fn find_scrcpy_in_dir(dir: &Path, depth: u8) -> Option<PathBuf> {
    let direct = dir.join("scrcpy.exe");
    if direct.is_file() {
        return Some(direct);
    }
    if depth == 0 {
        return None;
    }
    for entry in std::fs::read_dir(dir).ok()?.flatten() {
        let p = entry.path();
        if p.is_dir() {
            if let Some(found) = find_scrcpy_in_dir(&p, depth - 1) {
                return Some(found);
            }
        }
    }
    None
}

pub fn is_valid_scrcpy_window_candidate(class_name: &str, title: &str, exe_path: &str) -> bool {
    let cls = class_name.trim().to_lowercase();
    if matches!(
        cls.as_str(),
        "consolewindowclass" | "cascadia_hosting_window_class" | "pseudoconsolewindow"
    ) {
        return false;
    }
    let title_low = title.trim().to_lowercase();
    if [".exe", "powershell", "cmd", "terminal"]
        .iter()
        .any(|bad| title_low.contains(bad))
    {
        return false;
    }
    let exe_low = exe_path.trim().to_lowercase();
    cls == "sdl_app" || exe_low.ends_with("scrcpy.exe")
}

pub fn trim_black_letterbox(frame: &BgrImage, threshold: f32) -> BgrImage {
    let (w, h) = (frame.width as usize, frame.height as usize);
    if w < 50 || h < 50 || frame.is_empty() {
        return frame.clone();
    }

    let step = if w >= 200 && h >= 200 { 4 } else { 1 };
    let thresh_sum = threshold * 3.0;
    let sw = (w + step - 1) / step;
    let sh = (h + step - 1) / step;

    let mut first_row = None;
    let mut last_row = 0usize;
    for sy in 0..sh {
        let y = sy * step;
        let mut sum = 0u64;
        for sx in 0..sw {
            let idx = (y * w + sx * step) * 3;
            sum += frame.data[idx] as u64 + frame.data[idx + 1] as u64 + frame.data[idx + 2] as u64;
        }
        if (sum as f32 / sw as f32) > thresh_sum {
            if first_row.is_none() {
                first_row = Some(sy);
            }
            last_row = sy;
        }
    }

    let mut first_col = None;
    let mut last_col = 0usize;
    for sx in 0..sw {
        let x = sx * step;
        let mut sum = 0u64;
        for sy in 0..sh {
            let idx = (sy * step * w + x) * 3;
            sum += frame.data[idx] as u64 + frame.data[idx + 1] as u64 + frame.data[idx + 2] as u64;
        }
        if (sum as f32 / sh as f32) > thresh_sum {
            if first_col.is_none() {
                first_col = Some(sx);
            }
            last_col = sx;
        }
    }

    let (Some(r0), Some(c0)) = (first_row, first_col) else {
        return frame.clone();
    };

    let y1 = (r0 * step).min(h);
    let y2 = ((last_row + 1) * step).min(h);
    let x1 = (c0 * step).min(w);
    let x2 = ((last_col + 1) * step).min(w);
    if y2 <= y1 + 50 || x2 <= x1 + 50 || (x1 == 0 && y1 == 0 && x2 == w && y2 == h) {
        return frame.clone();
    }

    let nw = x2 - x1;
    let nh = y2 - y1;
    let mut cropped = Vec::with_capacity(nw * nh * 3);
    for y in y1..y2 {
        let start = (y * w + x1) * 3;
        let end = start + nw * 3;
        cropped.extend_from_slice(&frame.data[start..end]);
    }
    BgrImage {
        width: nw as u32,
        height: nh as u32,
        data: cropped,
    }
}

struct EnumSearchCtx {
    title_hint: String,
    device_model: String,
    exclude_title: String,
    candidates: Vec<(i32, i32, HWND)>,
}

unsafe fn get_process_image_name(pid: u32) -> String {
    let handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
    if handle.is_null() {
        return String::new();
    }
    let mut buf = [0u16; 512];
    let mut size = buf.len() as u32;
    let ok = QueryFullProcessImageNameW(handle, 0, buf.as_mut_ptr(), &mut size);
    CloseHandle(handle);
    if ok != 0 && size > 0 {
        String::from_utf16_lossy(&buf[..size as usize])
    } else {
        String::new()
    }
}

unsafe extern "system" fn enum_windows_cb(hwnd: HWND, lparam: LPARAM) -> BOOL {
    if IsWindowVisible(hwnd) == 0 || IsIconic(hwnd) != 0 {
        return TRUE;
    }
    let len = GetWindowTextLengthW(hwnd);
    if len <= 0 {
        return TRUE;
    }
    let mut title_buf = vec![0u16; (len + 1) as usize];
    let copied = GetWindowTextW(hwnd, title_buf.as_mut_ptr(), len + 1);
    if copied <= 0 {
        return TRUE;
    }
    let title = String::from_utf16_lossy(&title_buf[..copied as usize]);

    let ctx = &mut *(lparam as *mut EnumSearchCtx);
    if !ctx.exclude_title.is_empty() && title == ctx.exclude_title {
        return TRUE;
    }

    let mut cls_buf = [0u16; 128];
    let cls_len = GetClassNameW(hwnd, cls_buf.as_mut_ptr(), 128);
    let class_name = if cls_len > 0 {
        String::from_utf16_lossy(&cls_buf[..cls_len as usize])
    } else {
        String::new()
    };

    let mut pid: u32 = 0;
    GetWindowThreadProcessId(hwnd, &mut pid);
    let exe = get_process_image_name(pid).to_lowercase();

    if !is_valid_scrcpy_window_candidate(&class_name, &title, &exe) {
        return TRUE;
    }

    let mut rect = RECT {
        left: 0,
        top: 0,
        right: 0,
        bottom: 0,
    };
    GetClientRect(hwnd, &mut rect);
    let area = (rect.right - rect.left).max(0) * (rect.bottom - rect.top).max(0);
    if area < 200 * 200 {
        return TRUE;
    }

    let is_sdl = class_name.trim().eq_ignore_ascii_case("sdl_app");
    let is_scrcpy_proc = exe.ends_with("scrcpy.exe");
    let title_low = title.to_lowercase();
    let matches_hint =
        !ctx.title_hint.is_empty() && title_low.contains(&ctx.title_hint.to_lowercase());
    let matches_model =
        !ctx.device_model.is_empty() && title_low.contains(&ctx.device_model.to_lowercase());

    if matches_hint || (ctx.title_hint.is_empty() && (is_scrcpy_proc || matches_model)) {
        let priority = (if is_sdl { 4 } else { 0 })
            + (if is_scrcpy_proc { 3 } else { 0 })
            + (if matches_hint { 2 } else { 0 })
            + (if matches_model { 1 } else { 0 });
        ctx.candidates.push((priority, area, hwnd));
    }

    TRUE
}

pub fn find_scrcpy_window_hwnd(
    title_hint: &str,
    device_model: &str,
    exclude_title: &str,
) -> Option<HWND> {
    let mut ctx = EnumSearchCtx {
        title_hint: title_hint.to_string(),
        device_model: device_model.to_string(),
        exclude_title: exclude_title.to_string(),
        candidates: Vec::new(),
    };
    unsafe {
        EnumWindows(Some(enum_windows_cb), &mut ctx as *mut _ as LPARAM);
    }
    ctx.candidates.sort_by(|a, b| b.0.cmp(&a.0).then(b.1.cmp(&a.1)));
    ctx.candidates.first().map(|c| c.2)
}

pub fn capture_window_bgr(hwnd: HWND) -> Option<BgrImage> {
    if hwnd.is_null() {
        return None;
    }
    unsafe {
        if IsWindow(hwnd) == 0 || IsIconic(hwnd) != 0 {
            return None;
        }
        let mut rect = RECT {
            left: 0,
            top: 0,
            right: 0,
            bottom: 0,
        };
        if GetClientRect(hwnd, &mut rect) == 0 {
            return None;
        }
        let w = rect.right - rect.left;
        let h = rect.bottom - rect.top;
        if w < 100 || h < 100 {
            return None;
        }

        let hwnd_dc = GetWindowDC(hwnd);
        if hwnd_dc.is_null() {
            return None;
        }
        let mem_dc = CreateCompatibleDC(hwnd_dc);
        let bmp = CreateCompatibleBitmap(hwnd_dc, w, h);
        let old_obj = SelectObject(mem_dc, bmp as *mut c_void);

        let mut ok = PrintWindow(hwnd, mem_dc, PW_CLIENTONLY | PW_RENDERFULLCONTENT);
        if ok == 0 {
            ok = PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT);
        }

        let result = if ok != 0 {
            let mut bmi: BITMAPINFO = std::mem::zeroed();
            bmi.bmiHeader.biSize = std::mem::size_of::<BITMAPINFOHEADER>() as u32;
            bmi.bmiHeader.biWidth = w;
            bmi.bmiHeader.biHeight = -h; // Top-down DIB
            bmi.bmiHeader.biPlanes = 1;
            bmi.bmiHeader.biBitCount = 32;
            bmi.bmiHeader.biCompression = BI_RGB;

            let mut bgra = vec![0u8; (w * h * 4) as usize];
            let copied = GetDIBits(
                mem_dc,
                bmp,
                0,
                h as u32,
                bgra.as_mut_ptr() as *mut c_void,
                &mut bmi,
                DIB_RGB_COLORS,
            );
            if copied > 0 {
                let img = BgrImage::from_rgba_bytes(w as u32, h as u32, &bgra, true);
                let mean: f64 =
                    img.data.iter().step_by(16).map(|&b| b as f64).sum::<f64>()
                        / (img.data.len() / 16).max(1) as f64;
                if mean >= 1.5 {
                    Some(trim_black_letterbox(&img, 3.0))
                } else {
                    None
                }
            } else {
                None
            }
        } else {
            None
        };

        SelectObject(mem_dc, old_obj);
        DeleteObject(bmp as *mut c_void);
        DeleteDC(mem_dc);
        ReleaseDC(hwnd, hwnd_dc);
        result
    }
}

fn get_offscreen_position() -> (i32, i32) {
    unsafe {
        let vx = GetSystemMetrics(SM_XVIRTUALSCREEN) + GetSystemMetrics(SM_CXVIRTUALSCREEN) + 200;
        let vy = GetSystemMetrics(SM_YVIRTUALSCREEN);
        (vx, vy)
    }
}

fn apply_hidden_toolwindow_style(hwnd: HWND, vx: i32, vy: i32) {
    if hwnd.is_null() {
        return;
    }
    unsafe {
        let ex = GetWindowLongW(hwnd, GWL_EXSTYLE) as u32;
        let new_style = (ex & !WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE;
        if new_style != ex {
            SetWindowLongW(hwnd, GWL_EXSTYLE, new_style as i32);
        }
        SetWindowPos(
            hwnd,
            HWND_BOTTOM,
            vx,
            vy,
            0,
            0,
            SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        );
    }
}

fn is_hwnd_alive_and_visible(hwnd: Option<HWND>) -> bool {
    let Some(h) = hwnd else { return false };
    if h.is_null() {
        return false;
    }
    unsafe { IsWindow(h) != 0 && IsWindowVisible(h) != 0 && IsIconic(h) == 0 }
}

pub struct ScreenGrabber {
    pub mode: String,
    pub scrcpy_path: Option<String>,
    pub window_title: String,
    pub auto_launch: bool,
    pub hidden: bool,
    pub max_size: u32,
    pub max_fps: u32,
    pub bitrate: String,
    pub low_priority: bool,
    pub last_source: String,
    scrcpy_proc: Option<Child>,
    proc_is_hidden: bool,
    styled_hwnds: HashSet<usize>,
    offscreen_pos: (i32, i32),
    cached_user_hwnd: Option<HWND>,
    cached_hidden_hwnd: Option<HWND>,
    last_user_scan: Instant,
}

impl ScreenGrabber {
    pub fn new(
        mode: &str,
        scrcpy_path: &str,
        window_title: &str,
        auto_launch: bool,
        hidden: bool,
        max_size: u32,
        max_fps: u32,
        bitrate: &str,
        low_priority: bool,
    ) -> Self {
        Self {
            mode: mode.trim().to_lowercase(),
            scrcpy_path: find_scrcpy_executable(scrcpy_path),
            window_title: window_title.to_string(),
            auto_launch,
            hidden,
            max_size: max_size.max(480),
            max_fps: max_fps.max(1),
            bitrate: if bitrate.trim().is_empty() {
                "1M".into()
            } else {
                bitrate.trim().into()
            },
            low_priority,
            last_source: String::new(),
            scrcpy_proc: None,
            proc_is_hidden: false,
            styled_hwnds: HashSet::new(),
            offscreen_pos: (-3200, -3200),
            cached_user_hwnd: None,
            cached_hidden_hwnd: None,
            last_user_scan: Instant::now() - Duration::from_secs(30),
        }
    }

    fn find_user_hwnd(&mut self, device_model: &str) -> Option<HWND> {
        if is_hwnd_alive_and_visible(self.cached_user_hwnd) {
            return self.cached_user_hwnd;
        }
        self.cached_user_hwnd = None;
        if self.cached_hidden_hwnd.is_some()
            && self.last_user_scan.elapsed() < Duration::from_secs(10)
        {
            return None;
        }
        self.last_user_scan = Instant::now();
        self.cached_user_hwnd =
            find_scrcpy_window_hwnd(&self.window_title, device_model, HIDDEN_WINDOW_TITLE);
        self.cached_user_hwnd
    }

    fn find_hidden_hwnd(&mut self) -> Option<HWND> {
        if is_hwnd_alive_and_visible(self.cached_hidden_hwnd) {
            return self.cached_hidden_hwnd;
        }
        self.cached_hidden_hwnd = find_scrcpy_window_hwnd(HIDDEN_WINDOW_TITLE, "", "");
        self.cached_hidden_hwnd
    }

    pub fn ensure_scrcpy_running(
        &mut self,
        adb: &AdbClient,
        mut log: impl FnMut(String),
    ) -> bool {
        if self.mode == "adb" {
            return false;
        }
        if self.find_user_hwnd(&adb.device_model).is_some() {
            return true;
        }
        if self.hidden && self.find_hidden_hwnd().is_some() {
            return true;
        }
        let Some(exe) = self.scrcpy_path.clone() else {
            return false;
        };
        if !self.auto_launch {
            return false;
        }
        if let Some(child) = self.scrcpy_proc.as_mut() {
            if let Ok(None) = child.try_wait() {
                return true;
            }
        }
        let Some(serial) = adb.active_serial.clone() else {
            return false;
        };

        let mut cmd = Command::new(exe);
        cmd.args(["-s", &serial, "--no-audio"]);
        if self.hidden {
            let (vx, vy) = get_offscreen_position();
            self.offscreen_pos = (vx, vy);
            cmd.args([
                "--no-control",
                &format!("--max-size={}", self.max_size),
                &format!("--max-fps={}", self.max_fps),
                &format!("--video-bit-rate={}", self.bitrate),
                "--window-borderless",
                &format!("--window-x={}", vx),
                &format!("--window-y={}", vy),
                &format!("--window-title={}", HIDDEN_WINDOW_TITLE),
            ]);
        }

        let mut flags = CREATE_NO_WINDOW;
        if self.low_priority {
            flags |= BELOW_NORMAL_PRIORITY_CLASS;
        }
        cmd.stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(flags);

        match cmd.spawn() {
            Ok(child) => {
                if self.hidden {
                    MANAGED_SCRCPY_PID.store(child.id(), Ordering::SeqCst);
                }
                self.scrcpy_proc = Some(child);
                self.proc_is_hidden = self.hidden;
                let suffix = if self.hidden {
                    format!(" (hidden {}fps)", self.max_fps)
                } else {
                    String::new()
                };
                log(format!("[Vision] Started scrcpy{} for device {}", suffix, serial));
                true
            }
            Err(e) => {
                log(format!("[!] Failed to launch scrcpy: {}", e));
                false
            }
        }
    }

    pub fn capture(
        &mut self,
        adb: &mut AdbClient,
        mut log: impl FnMut(String),
    ) -> Option<BgrImage> {
        if self.mode == "auto" || self.mode == "scrcpy" {
            if let Some(hwnd) = self.find_user_hwnd(&adb.device_model) {
                if let Some(frame) = capture_window_bgr(hwnd) {
                    self.announce_source("scrcpy", &mut log);
                    return Some(frame);
                }
                self.cached_user_hwnd = None;
            }

            if self.auto_launch {
                self.ensure_scrcpy_running(adb, &mut log);
            }
            if self.hidden {
                if let Some(h_hwnd) = self.find_hidden_hwnd() {
                    let key = h_hwnd as usize;
                    if !self.styled_hwnds.contains(&key) {
                        apply_hidden_toolwindow_style(h_hwnd, self.offscreen_pos.0, self.offscreen_pos.1);
                        self.styled_hwnds.insert(key);
                    }
                    if let Some(frame) = capture_window_bgr(h_hwnd) {
                        if frame_has_variance(&frame) {
                            self.announce_source("scrcpy (hidden)", &mut log);
                            return Some(frame);
                        }
                    }
                }
            }
        }

        let frame = adb.capture_screen_bgr();
        if frame.is_some() {
            let src = if self.mode == "scrcpy" {
                "adb (scrcpy starting/unavailable)"
            } else {
                "adb"
            };
            self.announce_source(src, &mut log);
        }
        frame
    }

    fn announce_source(&mut self, source: &str, log: &mut impl FnMut(String)) {
        if self.last_source != source {
            log(format!("[Vision] Frame source: {}", source));
            self.last_source = source.to_string();
        }
    }

    pub fn stop_managed(&mut self, mut log: impl FnMut(String)) {
        if self.proc_is_hidden {
            MANAGED_SCRCPY_PID.store(0, Ordering::SeqCst);
            if let Some(mut child) = self.scrcpy_proc.take() {
                if let Ok(None) = child.try_wait() {
                    let _ = child.kill();
                    let _ = child.wait();
                    log("[Vision] Paused hidden scrcpy to save CPU & battery.".into());
                }
            }
            self.proc_is_hidden = false;
            self.styled_hwnds.clear();
            self.cached_hidden_hwnd = None;
            if self.last_source == "scrcpy (hidden)" {
                self.last_source.clear();
            }
        }
    }

    pub fn close(&mut self) {
        MANAGED_SCRCPY_PID.store(0, Ordering::SeqCst);
        if let Some(mut child) = self.scrcpy_proc.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
        self.proc_is_hidden = false;
        self.styled_hwnds.clear();
        self.cached_user_hwnd = None;
        self.cached_hidden_hwnd = None;
    }
}

impl Drop for ScreenGrabber {
    fn drop(&mut self) {
        self.close();
    }
}

fn frame_has_variance(frame: &BgrImage) -> bool {
    let samples: Vec<f64> = frame.data.iter().step_by(24).map(|&v| v as f64).collect();
    if samples.len() < 16 {
        return false;
    }
    let mean = samples.iter().sum::<f64>() / samples.len() as f64;
    let var = samples.iter().map(|v| (v - mean) * (v - mean)).sum::<f64>() / samples.len() as f64;
    var.sqrt() > 4.0
}
