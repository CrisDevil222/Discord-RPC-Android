#![cfg_attr(not(test), windows_subsystem = "windows")]

mod adb;
mod config;
mod gui;
mod i18n;
mod metadata;
mod ocr;
mod presence;
mod pubg_detector;
mod screen_grabber;
mod session;
mod updater;
mod version;
mod windows_app;

use crate::adb::AdbClient;
use crate::config::{base_dir, ensure_user_config_exists, load_config, GameRegistry};
use crate::i18n::tr;
use crate::metadata::MetadataResolver;
use crate::ocr::VisionEngine;
use crate::presence::PresenceManager;
use crate::screen_grabber::ScreenGrabber;
use crate::session::RpcSessionController;
use crate::updater::check_for_updates;
use crate::version::{APP_NAME, APP_VERSION};
use crate::windows_app::{
    attach_parent_console_if_needed, install_to_windows, set_process_low_priority,
    show_windows_message, uninstall_from_windows, SingleInstanceGuard,
};
use std::collections::HashSet;
use std::env;
use std::path::PathBuf;

#[derive(Default)]
struct CliArgs {
    config_path: Option<PathBuf>,
    cli: bool,
    minimized: bool,
    list_games: bool,
    once: bool,
    scrcpy: bool,
    install: bool,
    uninstall: bool,
    check_update: bool,
    version: bool,
    capture_source: Option<String>,
}

fn parse_args() -> CliArgs {
    let mut out = CliArgs::default();
    let mut iter = env::args().skip(1);
    while let Some(arg) = iter.next() {
        match arg.as_str() {
            "--cli" => out.cli = true,
            "--minimized" => out.minimized = true,
            "--list-games" => out.list_games = true,
            "--once" => out.once = true,
            "--scrcpy" => out.scrcpy = true,
            "--install" => out.install = true,
            "--uninstall" => out.uninstall = true,
            "--check-update" => out.check_update = true,
            "--version" | "-V" => out.version = true,
            "--config" => {
                if let Some(p) = iter.next() {
                    out.config_path = Some(PathBuf::from(p));
                }
            }
            "--capture-source" => {
                if let Some(s) = iter.next() {
                    out.capture_source = Some(s);
                }
            }
            _ => {
                if let Some(v) = arg.strip_prefix("--config=") {
                    out.config_path = Some(PathBuf::from(v));
                } else if let Some(v) = arg.strip_prefix("--capture-source=") {
                    out.capture_source = Some(v.to_string());
                }
            }
        }
    }
    out
}

fn cmd_list_games(adb: &mut AdbClient, resolver: &mut MetadataResolver) -> i32 {
    let serial = match adb.ensure_connected() {
        Ok(Some(s)) => s,
        Ok(None) => {
            println!("[-] No Android device found via USB or Wi-Fi ADB.");
            return 1;
        }
        Err(e) => {
            println!("[-] {}", e);
            return 1;
        }
    };

    let model = if adb.device_model.is_empty() {
        "Android"
    } else {
        &adb.device_model
    };
    println!("[+] Connected: {} ({})", serial, model);
    let detected = adb.get_installed_game_packages();
    let reg_pkgs: HashSet<String> = resolver.registry.all_packages().keys().cloned().collect();
    let mut all: Vec<String> = detected.union(&reg_pkgs).cloned().collect();
    all.sort();

    if all.is_empty() {
        println!("[-] No games found.");
        return 0;
    }

    println!(
        "\n{:<36} | {:<28} | {:<12} | Source",
        "Package", "Display Name", "Detector"
    );
    println!("{}", "-".repeat(96));
    for pkg in all {
        let meta = resolver.resolve(&pkg, &detected);
        let src = if detected.contains(&pkg) {
            "device"
        } else {
            "games.json"
        };
        let disp: String = meta.name.chars().take(28).collect();
        println!("{:<36} | {:<28} | {:<12} | {}", pkg, disp, meta.detector, src);
    }
    0
}

fn run() -> i32 {
    let args = parse_args();

    if args.version {
        attach_parent_console_if_needed();
        println!("{} v{} (Rust)", APP_NAME, APP_VERSION);
        return 0;
    }

    if args.install {
        return match install_to_windows(true) {
            Ok((msg, _)) => {
                if args.cli {
                    attach_parent_console_if_needed();
                    println!("{}", msg);
                } else {
                    show_windows_message(APP_NAME, &msg);
                }
                0
            }
            Err(err) => {
                show_windows_message(APP_NAME, &err);
                1
            }
        };
    }

    if args.uninstall {
        return match uninstall_from_windows() {
            Ok(msg) => {
                if args.cli {
                    attach_parent_console_if_needed();
                    println!("{}", msg);
                } else {
                    show_windows_message(APP_NAME, &msg);
                }
                0
            }
            Err(_) => 1,
        };
    }

    if args.config_path.is_none() {
        ensure_user_config_exists(None);
    }
    let config = load_config(args.config_path.as_deref());

    if args.check_update {
        attach_parent_console_if_needed();
        let info = check_for_updates(&config.updates.github_token);
        if !info.error.is_empty() {
            println!("[!] {}", info.error);
            return 1;
        }
        if info.is_update_available {
            println!(
                "[+] Update available: v{} (current: v{})",
                info.latest_version, info.current_version
            );
            println!("    URL: {}", info.release_url);
        } else {
            println!(
                "[+] You are already on the latest version (v{}).",
                info.current_version
            );
        }
        return 0;
    }

    set_process_low_priority(config.performance.low_priority_process);

    let cli_mode = args.cli
        || args.list_games
        || args.once
        || args.scrcpy
        || args.capture_source.is_some();

    if !cli_mode {
        let Some(_guard) = SingleInstanceGuard::acquire() else {
            show_windows_message(APP_NAME, tr(&config.language, "already_running_msg"));
            return 0;
        };
        let start_min = args.minimized || config.start_minimized;
        return gui::launch_gui(args.config_path, start_min);
    }

    attach_parent_console_if_needed();

    let mut adb = match AdbClient::new(
        &config.adb_path,
        &config.connection_mode,
        &config.phone_ip,
        config.phone_port,
    ) {
        Ok(a) => a,
        Err(e) => {
            println!("[-] {}", e);
            return 1;
        }
    };

    let registry = GameRegistry::new(None);
    let mut resolver = MetadataResolver::new(
        registry,
        config.auto_detect_games,
        &config.play_store_country,
        &config.play_store_lang,
        None,
    );

    if args.list_games {
        return cmd_list_games(&mut adb, &mut resolver);
    }

    if !config.is_client_id_configured() {
        println!("[!] Discord Application Client ID is not configured!");
        println!(
            "    Edit 'client_id' in {}",
            base_dir().join("config.json").display()
        );
        return 1;
    }

    let mode = args
        .capture_source
        .as_deref()
        .unwrap_or(&config.vision.scrcpy.mode);
    let grabber = ScreenGrabber::new(
        mode,
        &config.vision.scrcpy.path,
        &config.vision.scrcpy.window_title,
        args.scrcpy || config.vision.scrcpy.auto_launch,
        if args.scrcpy {
            false
        } else {
            config.vision.scrcpy.hidden
        },
        config.vision.scrcpy.max_size,
        config.vision.scrcpy.max_fps,
        &config.vision.scrcpy.bitrate,
        config.performance.low_priority_process,
    );
    let mut presence = PresenceManager::new(
        &config.client_id,
        &config.display.status_display_type,
        &config.display.fallback_image,
    );
    let vision = if config.vision.enabled {
        Some(VisionEngine::new(config.performance.ocr_threads))
    } else {
        None
    };

    println!("[*] Starting {} v{} (Native Rust)...", APP_NAME, APP_VERSION);
    println!(
        "[*] ADB: {} (mode={}) | Performance: {} ({} OCR threads)",
        adb.adb_path, config.connection_mode, config.performance.preset, config.performance.ocr_threads
    );
    if presence.connect() {
        println!("[+] Connected to Discord Desktop IPC!");
    } else {
        println!("[!] Waiting for Discord Desktop (will auto-reconnect once opened).");
    }

    let mut controller =
        RpcSessionController::new(config, adb, resolver, presence, vision, grabber);

    loop {
        controller.tick(|line| println!("{}", line));
        if args.once {
            break;
        }
        std::thread::sleep(controller.recommended_sleep());
    }
    controller.shutdown();
    0
}

fn main() {
    std::process::exit(run());
}
