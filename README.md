# Discord-RPC-Android (`v3.0.0` — Native Rust)

Displays live Discord Rich Presence for Android games from your Windows PC over USB or Wi-Fi ADB (including Android 11+ Wireless Debugging), now rewritten from the ground up in **100% Native Rust (`rust_app/`)** as an instant-startup **~24 MB** single-file `.exe` (down from ~105 MB Python/PyInstaller) while keeping **deep 8-stage PUBG Mobile PaddleOCR ONNX Vision** and full **Discord Phoenix (Rust) & Electron** compatibility.

## Key Features

- **100% Native Rust Desktop Engine (`rust_app/`):**
  - Single-file `Discord-RPC-Android.exe` (~24 MB, >77% smaller than the Python build) with instant `<0.1s` cold startup, zero Python runtime dependency, and embedded compressed PaddleOCR ONNX models + `onnxruntime.dll`.
  - Direct Win32 duplex Named Pipe IPC (`\\.\pipe\discord-ipc-*`) compatible with both **Discord Phoenix (Rust client)** and classic Electron Discord Desktop, promoting the game title to the bold header (`Playing <Game Name>`) with official Play Store icons.
- **PUBG Mobile 8-Stage ONNX Vision (`rust_app/src/ocr.rs`, `rust_app/src/pubg_detector.rs`):**
  - Powered by `PP-OCRv6_det_tiny.onnx` + `latin_PP-OCRv5_rec_mobile.onnx` via Rust ONNX Runtime (`ort`), reading both Vietnamese and English in-game UI across PUBG Mobile VN / Global / KR / TW / BGMI:
  - Tracks **Launching Game → In Lobby → Selecting Mode → Spawn Island → Parachuting → In Match → Match Results (`#N`) → Returning to Lobby**, plus Game Mode, Map, Themed Event, Ranked/Unranked, Squad count (`2/4`), and Perspective (`TPP`/`FPP`).
- **Lightweight Generic Mode for All Other Games:**
  - Every other Android game (Garena Liên Quân Mobile, Honor of Kings, MLBB, Call of Duty: Mobile, Zenless Zone Zero, and auto-detected Google Play Store games) displays a clean `Playing` / `Đang chơi` status with zero OCR or `scrcpy` overhead.
- **5-Tab Bilingual Desktop GUI (`egui` / `eframe`) & Windows Integration:**
  - Instant **English / Tiếng Việt** switcher with full Vietnamese diacritics rendering (`Segoe UI`).
  - Hidden off-screen `scrcpy` (`WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE`, 1 FPS, 960px, `BELOW_NORMAL_PRIORITY_CLASS`) captured via Win32 GDI `PrintWindow`.
  - System Tray (`tray-icon`), Single-Instance mutex, 1-click **Install to Windows** (`%LOCALAPPDATA%\Programs\DiscordRPCAndroid`), Start Menu & Desktop shortcuts, **Launch with Windows**, and built-in **GitHub Releases Auto-Updater**.

## Quick Start (`.exe`)

1. Download **`Discord-RPC-Android.exe`** from GitHub **Releases** (or build via `python build_exe.py`).
2. Enable **USB Debugging** or **Wireless Debugging** on your Android device and keep **Discord Desktop** (Phoenix or classic) open on your PC.
3. Launch `Discord-RPC-Android.exe`. In **Updates & App**, click **Install to Windows** to add Start Menu & Desktop shortcuts, and optionally enable **Launch automatically with Windows** in **Settings**.

CLI flags supported directly by `Discord-RPC-Android.exe`:
```powershell
.\dist\Discord-RPC-Android.exe --cli           # Terminal mode
.\dist\Discord-RPC-Android.exe --minimized     # Start minimized to System Tray
.\dist\Discord-RPC-Android.exe --list-games    # List detected Android games
.\dist\Discord-RPC-Android.exe --once          # Run a single detection + RPC tick
.\dist\Discord-RPC-Android.exe --check-update  # Check GitHub Releases
.\dist\Discord-RPC-Android.exe --install       # Install to Windows & create shortcuts
.\dist\Discord-RPC-Android.exe --uninstall     # Uninstall from Windows
.\dist\Discord-RPC-Android.exe --version       # Show version
```

## Building the Native Rust App from Source

Stage the 2 ONNX models (`PP-OCRv6_det_tiny.onnx`, `latin_PP-OCRv5_rec_mobile.onnx`) and `onnxruntime.dll` into `rust_app/embedded/` (automated by `build_exe.py`), then run:

```powershell
# Run unit + live ONNX OCR integration tests
cd rust_app
cargo test

# Build optimized LTO single-file release executable -> dist/Discord-RPC-Android.exe
cd ..
.\.venv\Scripts\python.exe build_exe.py
```

## Standalone Android App (`android_app/` — No PC Needed)

A native Kotlin Android companion (`Discord-RPC-Mobile.apk` in **Releases**) lets you broadcast live Discord Rich Presence directly from your Android phone when away from your PC, complete with built-in Discord sign-in, `UsageStatsManager` game detection, Play Store artwork resolution, and optional on-device ML Kit PUBG Mobile OCR:
```powershell
cd android_app
gradle assembleRelease
```
