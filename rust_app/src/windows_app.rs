use crate::config::base_dir;
use crate::version::{APP_ID, APP_NAME, APP_PUBLISHER, APP_VERSION, EXE_ASSET_NAME};
use std::env;
use std::fs;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use windows_sys::Win32::Foundation::{CloseHandle, ERROR_ALREADY_EXISTS, GetLastError, HANDLE};
use windows_sys::Win32::System::Console::{ATTACH_PARENT_PROCESS, AttachConsole};
use windows_sys::Win32::System::Threading::{
    BELOW_NORMAL_PRIORITY_CLASS, CreateMutexW, GetCurrentProcess, NORMAL_PRIORITY_CLASS,
    SetPriorityClass,
};
use windows_sys::Win32::UI::WindowsAndMessaging::{MB_ICONINFORMATION, MB_OK, MessageBoxW};
use winreg::enums::{HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE};
use winreg::RegKey;

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const RUN_REG_PATH: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
pub const EMBEDDED_ICO_BYTES: &[u8] = include_bytes!("../embedded/app_icon.ico");

fn to_wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

pub fn attach_parent_console_if_needed() {
    unsafe {
        let _ = AttachConsole(ATTACH_PARENT_PROCESS);
    }
}

pub fn show_windows_message(title: &str, message: &str) {
    let w_title = to_wide(title);
    let w_msg = to_wide(message);
    unsafe {
        MessageBoxW(
            std::ptr::null_mut(),
            w_msg.as_ptr(),
            w_title.as_ptr(),
            MB_OK | MB_ICONINFORMATION,
        );
    }
}

pub fn set_process_low_priority(enabled: bool) -> bool {
    unsafe {
        let handle = GetCurrentProcess();
        let cls = if enabled {
            BELOW_NORMAL_PRIORITY_CLASS
        } else {
            NORMAL_PRIORITY_CLASS
        };
        SetPriorityClass(handle, cls) != 0
    }
}

pub struct SingleInstanceGuard {
    handle: HANDLE,
}

impl SingleInstanceGuard {
    pub fn acquire() -> Option<Self> {
        let name = to_wide(&format!("Local\\{}_SingleInstance", APP_ID));
        unsafe {
            let h = CreateMutexW(std::ptr::null(), 0, name.as_ptr());
            if h.is_null() {
                return Some(Self {
                    handle: std::ptr::null_mut(),
                });
            }
            if GetLastError() == ERROR_ALREADY_EXISTS {
                CloseHandle(h);
                return None;
            }
            Some(Self { handle: h })
        }
    }
}

impl Drop for SingleInstanceGuard {
    fn drop(&mut self) {
        if !self.handle.is_null() {
            unsafe {
                CloseHandle(self.handle);
            }
        }
    }
}

pub fn get_install_dir() -> PathBuf {
    let local = env::var("LOCALAPPDATA").unwrap_or_else(|_| {
        env::var("USERPROFILE")
            .map(|p| format!(r"{}\AppData\Local", p))
            .unwrap_or_else(|_| ".".into())
    });
    PathBuf::from(local).join("Programs").join(APP_ID)
}

pub fn get_installed_exe_path() -> PathBuf {
    get_install_dir().join(EXE_ASSET_NAME)
}

pub fn get_start_menu_shortcut_path() -> PathBuf {
    let appdata = env::var("APPDATA").unwrap_or_else(|_| {
        env::var("USERPROFILE")
            .map(|p| format!(r"{}\AppData\Roaming", p))
            .unwrap_or_else(|_| ".".into())
    });
    PathBuf::from(appdata)
        .join("Microsoft")
        .join("Windows")
        .join("Start Menu")
        .join("Programs")
        .join(format!("{}.lnk", APP_NAME))
}

pub fn get_desktop_shortcut_path() -> PathBuf {
    let prof = env::var("USERPROFILE").unwrap_or_else(|_| ".".into());
    PathBuf::from(prof)
        .join("Desktop")
        .join(format!("{}.lnk", APP_NAME))
}

pub fn is_installed_in_windows() -> bool {
    get_installed_exe_path().is_file()
}

pub fn is_startup_enabled() -> bool {
    let hkcu = RegKey::predef(HKEY_CURRENT_USER);
    if let Ok(key) = hkcu.open_subkey_with_flags(RUN_REG_PATH, KEY_READ) {
        if let Ok(val) = key.get_value::<String, _>(APP_ID) {
            return !val.trim().is_empty();
        }
    }
    false
}

pub fn set_startup_enabled(
    enabled: bool,
    minimized: bool,
    exe_override: Option<&Path>,
) -> Result<String, String> {
    let hkcu = RegKey::predef(HKEY_CURRENT_USER);
    let key = hkcu
        .open_subkey_with_flags(RUN_REG_PATH, KEY_SET_VALUE)
        .map_err(|e| format!("Failed to open HKCU Run registry: {}", e))?;

    if enabled {
        let exe = exe_override
            .map(|p| p.to_path_buf())
            .or_else(|| env::current_exe().ok())
            .ok_or_else(|| "Cannot determine executable path".to_string())?;
        let extra = if minimized { " --minimized" } else { "" };
        let cmd = format!("\"{}\"{}", exe.display(), extra);
        key.set_value(APP_ID, &cmd)
            .map_err(|e| format!("Failed to write startup key: {}", e))?;
        Ok("Enabled Start with Windows.".into())
    } else {
        let _ = key.delete_value(APP_ID);
        Ok("Disabled Start with Windows.".into())
    }
}

pub fn create_windows_shortcut(
    target_path: &Path,
    shortcut_path: &Path,
    icon_path: Option<&Path>,
    working_dir: Option<&Path>,
) -> bool {
    if let Some(parent) = shortcut_path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let work = working_dir
        .or_else(|| target_path.parent())
        .unwrap_or_else(|| Path::new("."));
    let icon = icon_path
        .filter(|p| p.is_file())
        .map(|p| p.display().to_string())
        .unwrap_or_else(|| format!("{},0", target_path.display()));

    let esc = |s: &str| s.replace('\'', "''");
    let script = format!(
        "$ws = New-Object -ComObject WScript.Shell; \
         $s = $ws.CreateShortcut('{}'); \
         $s.TargetPath = '{}'; \
         $s.WorkingDirectory = '{}'; \
         $s.IconLocation = '{}'; \
         $s.Description = '{}'; \
         $s.Save()",
        esc(&shortcut_path.display().to_string()),
        esc(&target_path.display().to_string()),
        esc(&work.display().to_string()),
        esc(&icon),
        esc(APP_NAME)
    );

    Command::new("powershell")
        .args([
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-Command",
            &script,
        ])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW)
        .status()
        .map(|st| st.success() && shortcut_path.is_file())
        .unwrap_or(false)
}

pub fn install_to_windows(create_desktop_shortcut: bool) -> Result<(String, PathBuf), String> {
    let install_dir = get_install_dir();
    fs::create_dir_all(&install_dir)
        .map_err(|e| format!("Failed to create {}: {}", install_dir.display(), e))?;
    let target_exe = get_installed_exe_path();
    let current_exe = env::current_exe().map_err(|e| e.to_string())?;

    if current_exe.canonicalize().ok() != target_exe.canonicalize().ok() {
        fs::copy(&current_exe, &target_exe)
            .map_err(|e| format!("Failed to copy executable: {}", e))?;
    }

    let base = base_dir();
    for fname in ["config.json", "games.json"] {
        let src = base.join(fname);
        let dst = install_dir.join(fname);
        if src.is_file() && !dst.exists() {
            let _ = fs::copy(&src, &dst);
        }
    }

    let ico_path = install_dir.join("app_icon.ico");
    let _ = fs::write(&ico_path, EMBEDDED_ICO_BYTES);

    create_windows_shortcut(
        &target_exe,
        &get_start_menu_shortcut_path(),
        Some(&ico_path),
        Some(&install_dir),
    );
    if create_desktop_shortcut {
        create_windows_shortcut(
            &target_exe,
            &get_desktop_shortcut_path(),
            Some(&ico_path),
            Some(&install_dir),
        );
    }

    register_uninstall_entry(&install_dir, &target_exe, &ico_path);
    if is_startup_enabled() {
        let _ = set_startup_enabled(true, true, Some(&target_exe));
    }

    Ok((
        format!(
            "Installed successfully to {} (Start Menu & Desktop).",
            install_dir.display()
        ),
        target_exe,
    ))
}

fn register_uninstall_entry(install_dir: &Path, exe_path: &Path, icon_path: &Path) {
    let hkcu = RegKey::predef(HKEY_CURRENT_USER);
    let subkey = format!(
        r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{}",
        APP_ID
    );
    if let Ok((key, _)) = hkcu.create_subkey(&subkey) {
        let size_kb = (fs::metadata(exe_path).map(|m| m.len()).unwrap_or(20_000_000) / 1024) as u32;
        let _ = key.set_value("DisplayName", &APP_NAME);
        let _ = key.set_value("DisplayVersion", &APP_VERSION);
        let _ = key.set_value("Publisher", &APP_PUBLISHER);
        let _ = key.set_value("InstallLocation", &install_dir.display().to_string());
        let _ = key.set_value("DisplayIcon", &icon_path.display().to_string());
        let _ = key.set_value(
            "UninstallString",
            &format!("\"{}\" --uninstall", exe_path.display()),
        );
        let _ = key.set_value("EstimatedSize", &size_kb);
        let _ = key.set_value("NoModify", &1u32);
        let _ = key.set_value("NoRepair", &1u32);
    }
}

pub fn uninstall_from_windows() -> Result<String, String> {
    let _ = set_startup_enabled(false, false, None);
    for lnk in [get_start_menu_shortcut_path(), get_desktop_shortcut_path()] {
        let _ = fs::remove_file(lnk);
    }
    let hkcu = RegKey::predef(HKEY_CURRENT_USER);
    let subkey = format!(
        r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{}",
        APP_ID
    );
    let _ = hkcu.delete_subkey_all(&subkey);

    let install_dir = get_install_dir();
    let cur = env::current_exe().ok();
    let running_inside = cur
        .as_ref()
        .map(|p| p.starts_with(&install_dir))
        .unwrap_or(false);

    if install_dir.is_dir() && !running_inside {
        let _ = fs::remove_dir_all(&install_dir);
    } else if install_dir.is_dir() {
        let ps = format!(
            "Start-Sleep -Seconds 2; Remove-Item -LiteralPath '{}' -Recurse -Force -ErrorAction SilentlyContinue",
            install_dir.display().to_string().replace('\'', "''")
        );
        let _ = Command::new("powershell")
            .args(["-NoProfile", "-WindowStyle", "Hidden", "-Command", &ps])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW)
            .spawn();
    }

    Ok("Removed shortcuts, startup entry, and Windows app registration.".into())
}

pub fn open_folder_in_explorer(path: &Path) {
    let dir = if path.is_dir() {
        path
    } else {
        path.parent().unwrap_or(Path::new("."))
    };
    let _ = Command::new("explorer").arg(dir).spawn();
}

pub fn load_embedded_icon_rgba(target_size: u32) -> (Vec<u8>, u32, u32) {
    if let Ok(img) = image::load_from_memory(EMBEDDED_ICO_BYTES) {
        let resized = img.resize_exact(
            target_size,
            target_size,
            image::imageops::FilterType::Lanczos3,
        );
        let rgba = resized.to_rgba8();
        let (w, h) = rgba.dimensions();
        return (rgba.into_raw(), w, h);
    }
    (
        vec![88, 101, 242, 255].repeat((target_size * target_size) as usize),
        target_size,
        target_size,
    )
}
