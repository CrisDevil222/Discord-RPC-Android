use crate::version::{is_newer_version, APP_VERSION, EXE_ASSET_NAME, GITHUB_REPO};
use serde_json::Value;
use std::env;
use std::fs::{self, File};
use std::io::{Read, Write};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::Duration;

const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[allow(dead_code)]
#[derive(Debug, Clone)]
pub struct UpdateInfo {
    pub current_version: String,
    pub latest_version: String,
    pub tag_name: String,
    pub release_url: String,
    pub notes: String,
    pub asset_name: String,
    pub asset_api_url: String,
    pub asset_download_url: String,
    pub asset_size: u64,
    pub is_update_available: bool,
    pub auth_source: String,
    pub error: String,
}

pub fn resolve_github_token(configured_token: &str) -> (String, String) {
    let tok = configured_token.trim();
    if !tok.is_empty() {
        return (tok.to_string(), "config".into());
    }
    for key in ["GITHUB_TOKEN", "GH_TOKEN"] {
        if let Ok(v) = env::var(key) {
            if !v.trim().is_empty() {
                return (v.trim().to_string(), "env".into());
            }
        }
    }

    if let Ok(out) = Command::new("gh")
        .args(["auth", "token"])
        .stdin(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW)
        .output()
    {
        if out.status.success() {
            let cli_tok = String::from_utf8_lossy(&out.stdout).trim().to_string();
            if !cli_tok.is_empty() {
                return (cli_tok, "gh-cli".into());
            }
        }
    }
    (String::new(), "public".into())
}

pub fn check_for_updates(github_token: &str) -> UpdateInfo {
    let (token, auth_source) = resolve_github_token(github_token);
    let url = format!("https://api.github.com/repos/{}/releases/latest", GITHUB_REPO);
    let default_rel_url = format!("https://github.com/{}/releases", GITHUB_REPO);

    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(8))
        .timeout_read(Duration::from_secs(8))
        .build();

    let mut req = agent
        .get(&url)
        .set("Accept", "application/vnd.github+json")
        .set("User-Agent", &format!("Discord-RPC-Android/{}", APP_VERSION));
    if !token.is_empty() {
        req = req.set("Authorization", &format!("Bearer {}", token));
    }

    let data: Value = match req.call() {
        Ok(resp) => match resp.into_json() {
            Ok(v) => v,
            Err(e) => {
                return UpdateInfo {
                    current_version: APP_VERSION.into(),
                    latest_version: APP_VERSION.into(),
                    tag_name: format!("v{}", APP_VERSION),
                    release_url: default_rel_url,
                    notes: String::new(),
                    asset_name: String::new(),
                    asset_api_url: String::new(),
                    asset_download_url: String::new(),
                    asset_size: 0,
                    is_update_available: false,
                    auth_source,
                    error: format!("Invalid GitHub JSON response: {}", e),
                };
            }
        },
        Err(ureq::Error::Status(code, _)) => {
            let msg = if matches!(code, 401 | 403 | 404) && token.is_empty() {
                "GitHub repository is private. Please sign in via `gh auth login` or enter a GitHub Token in Updates.".into()
            } else {
                format!("Failed to check for updates (HTTP {}).", code)
            };
            return UpdateInfo {
                current_version: APP_VERSION.into(),
                latest_version: APP_VERSION.into(),
                tag_name: format!("v{}", APP_VERSION),
                release_url: default_rel_url,
                notes: String::new(),
                asset_name: String::new(),
                asset_api_url: String::new(),
                asset_download_url: String::new(),
                asset_size: 0,
                is_update_available: false,
                auth_source,
                error: msg,
            };
        }
        Err(e) => {
            return UpdateInfo {
                current_version: APP_VERSION.into(),
                latest_version: APP_VERSION.into(),
                tag_name: format!("v{}", APP_VERSION),
                release_url: default_rel_url,
                notes: String::new(),
                asset_name: String::new(),
                asset_api_url: String::new(),
                asset_download_url: String::new(),
                asset_size: 0,
                is_update_available: false,
                auth_source,
                error: format!("Update server connection error: {}", e),
            };
        }
    };

    let tag = data
        .get("tag_name")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();
    let latest_ver = tag
        .trim_start_matches(['v', 'V'])
        .trim()
        .to_string();
    let latest_ver = if latest_ver.is_empty() {
        APP_VERSION.to_string()
    } else {
        latest_ver
    };
    let release_url = data
        .get("html_url")
        .and_then(|v| v.as_str())
        .unwrap_or(&default_rel_url)
        .to_string();
    let notes = data
        .get("body")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();

    let mut chosen = Value::Null;
    if let Some(arr) = data.get("assets").and_then(|v| v.as_array()) {
        for asset in arr {
            let name = asset.get("name").and_then(|v| v.as_str()).unwrap_or("");
            if name.eq_ignore_ascii_case(EXE_ASSET_NAME) || name.to_lowercase().ends_with(".exe") {
                chosen = asset.clone();
                if name.eq_ignore_ascii_case(EXE_ASSET_NAME) {
                    break;
                }
            }
        }
    }

    let is_upd = is_newer_version(
        if tag.is_empty() { &latest_ver } else { &tag },
        APP_VERSION,
    );
    UpdateInfo {
        current_version: APP_VERSION.into(),
        latest_version: latest_ver.clone(),
        tag_name: if tag.is_empty() {
            format!("v{}", latest_ver)
        } else {
            tag
        },
        release_url,
        notes,
        asset_name: chosen
            .get("name")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string(),
        asset_api_url: chosen
            .get("url")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string(),
        asset_download_url: chosen
            .get("browser_download_url")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string(),
        asset_size: chosen.get("size").and_then(|v| v.as_u64()).unwrap_or(0),
        is_update_available: is_upd,
        auth_source,
        error: String::new(),
    }
}

pub fn download_update_asset(
    info: &UpdateInfo,
    destination: &Path,
    github_token: &str,
    mut on_progress: impl FnMut(u64, u64),
) -> Result<PathBuf, String> {
    let (token, _) = resolve_github_token(github_token);
    let url = if !token.is_empty() && !info.asset_api_url.is_empty() {
        &info.asset_api_url
    } else if !info.asset_download_url.is_empty() {
        &info.asset_download_url
    } else {
        return Err("This release does not include an .exe asset.".into());
    };

    if let Some(parent) = destination.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let tmp_path = destination.with_extension("exe.part");

    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(15))
        .timeout_read(Duration::from_secs(120))
        .build();

    let mut req = agent
        .get(url)
        .set("Accept", "application/octet-stream")
        .set("User-Agent", &format!("Discord-RPC-Android/{}", APP_VERSION));
    if !token.is_empty() {
        req = req.set("Authorization", &format!("Bearer {}", token));
    }

    let resp = req.call().map_err(|e| e.to_string())?;
    let total = if info.asset_size > 0 {
        info.asset_size
    } else {
        resp.header("Content-Length")
            .and_then(|s| s.parse::<u64>().ok())
            .unwrap_or(0)
    };

    let mut reader = resp.into_reader();
    let mut file = File::create(&tmp_path).map_err(|e| e.to_string())?;
    let mut buf = [0u8; 65536];
    let mut downloaded = 0u64;
    let mut first_two = [0u8; 2];

    loop {
        let n = reader.read(&mut buf).map_err(|e| e.to_string())?;
        if n == 0 {
            break;
        }
        if downloaded == 0 && n >= 2 {
            first_two.copy_from_slice(&buf[..2]);
        }
        file.write_all(&buf[..n]).map_err(|e| e.to_string())?;
        downloaded += n as u64;
        on_progress(downloaded, total);
    }
    drop(file);

    if &first_two != b"MZ" || downloaded < 1_000_000 {
        let _ = fs::remove_file(&tmp_path);
        return Err("Downloaded file is not a valid Windows .exe binary.".into());
    }

    fs::rename(&tmp_path, destination).map_err(|e| e.to_string())?;
    Ok(destination.to_path_buf())
}

pub fn launch_self_update_helper(new_exe: &Path, current_exe: &Path) -> bool {
    let pid = std::process::id();
    let esc = |s: &str| s.replace('\'', "''");
    let bak = current_exe.with_extension("exe.bak");
    let script_path = env::temp_dir().join(format!("discord_rpc_rust_update_{}.ps1", pid));

    let ps = format!(
        "$targetPid = {pid}\n\
         for ($i = 0; $i -lt 80; $i++) {{\n\
             if (-not (Get-Process -Id $targetPid -ErrorAction SilentlyContinue)) {{ break }}\n\
             Start-Sleep -Milliseconds 200\n\
         }}\n\
         Start-Sleep -Milliseconds 300\n\
         $src = '{src}'\n\
         $dst = '{dst}'\n\
         $bak = '{bak}'\n\
         for ($t = 0; $t -lt 15; $t++) {{\n\
             try {{\n\
                 if (Test-Path -LiteralPath $dst) {{ Move-Item -LiteralPath $dst -Destination $bak -Force }}\n\
                 Move-Item -LiteralPath $src -Destination $dst -Force\n\
                 Remove-Item -LiteralPath $bak -Force -ErrorAction SilentlyContinue\n\
                 break\n\
             }} catch {{\n\
                 Start-Sleep -Milliseconds 300\n\
             }}\n\
         }}\n\
         Start-Process -FilePath $dst -WorkingDirectory (Split-Path -Parent $dst)\n\
         Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue",
        pid = pid,
        src = esc(&new_exe.display().to_string()),
        dst = esc(&current_exe.display().to_string()),
        bak = esc(&bak.display().to_string())
    );

    if fs::write(&script_path, ps).is_err() {
        return false;
    }

    Command::new("powershell")
        .args([
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            &script_path.display().to_string(),
        ])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
        .is_ok()
}
