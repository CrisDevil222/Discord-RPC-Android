# Discord-RPC-Android

Displays live Discord Rich Presence for Android games from your PC over USB or Wi-Fi ADB (including Android 11+ Wireless Debugging), featuring **deep 8-stage PUBG Mobile Vision OCR** (Launching Game → In Lobby → Selecting Map → Matchmaking → Loading Match → In Match → Match Results with placement `#N` → Returning to Lobby, plus Game Mode, Map, Themed Event, Ranked/Unranked, Perspective, and Squad size) and lightweight **`Playing`** status for all other Android games.

## Key Features

- **PUBG Mobile Deep Detection (`detectors/pubg_mobile.py`):** Works across PUBG Mobile VN / Global / Flash / BETA — reads both Vietnamese and English in-game UI and outputs clean **English** or **Vietnamese** Discord Rich Presence (switchable anytime, e.g., `In Match • Classic - Erangel (Arctic Chronicles) - Ranked • Squad 2/4 • TPP` or `Trong trận • Cổ Điển - Erangel (Sử Thi Băng Giá) - Xếp Hạng • Squad 2/4 • TPP`).
- **Lightweight Generic Mode for All Other Games (`detectors/generic.py`):** Every other Android game (Garena Liên Quân Mobile, Honor of Kings, MLBB, Call of Duty: Mobile, Zenless Zone Zero, and auto-detected Play Store games) shows a clean `Playing` / `Đang chơi` status with official Play Store artwork (device model & battery hidden by default) — with zero Vision OCR or `scrcpy` overhead.
- **Bilingual UI & Rich Presence (`core/i18n.py`):** Switch instantly between **English** and **Tiếng Việt** directly from the sidebar or Settings without restarting the app.
- **Ultra-Low CPU Usage (`core/vision.py`, `core/screen_grabber.py`, `core/session.py`):**
  - ONNX Runtime limited to 2 threads by default (`allow_spinning=0`, `Det.limit_type="max"`, `cv2.setNumThreads(2)`).
  - Runs app & hidden `scrcpy` (1 FPS, 960px, 1 Mbps) at `BELOW_NORMAL_PRIORITY_CLASS` so PC games and apps never lag.
  - Adaptive intervals: slows OCR to 6s once a match is settled, slows ADB polling to 4s when idle/screen-off, and pauses GUI redraws while minimized to the System Tray.
  - 3 built-in CPU presets: **Eco CPU** (1 thread), **Balanced** (2 threads — default), and **Fast** (3 threads).
- **Native Windows App Experience (`gui.py`, `core/windows_app.py`, `core/updater.py`):**
  - Full compatibility with both **Discord Phoenix (Rust / GPUI)** and classic Electron Discord Desktop clients.
  - 1-click **Install to Windows** (`%LOCALAPPDATA%\Programs\DiscordRPCAndroid`, Start Menu & Desktop shortcuts, Windows Installed Apps entry, and Uninstall).
  - **Launch with Windows**, **Start Minimized to Tray (`--minimized`)**, and **Single-Instance** lock.
  - Built-in **Auto-Updater** via GitHub Releases (supports both public and private repos via `gh` CLI or optional GitHub Token).

## Quick Start (`.exe`)

1. Download `Discord-RPC-Android.exe` from GitHub **Releases** (or build via `.\.venv\Scripts\python.exe build_exe.py`).
2. Enable **USB Debugging** or **Wireless Debugging** on your Android device and keep **Discord Desktop** open on your PC.
3. Launch `Discord-RPC-Android.exe`. In **Updates & App**, click **Install to Windows** to add Start Menu & Desktop shortcuts, and optionally enable **Launch automatically with Windows** in **Settings**.

## Running from Python Source

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

CLI options:
```powershell
.\.venv\Scripts\python.exe main.py --cli           # Terminal mode
.\.venv\Scripts\python.exe main.py --minimized     # Start minimized to tray
.\.venv\Scripts\python.exe main.py --list-games    # List detected Android games
.\.venv\Scripts\python.exe main.py --check-update  # Check GitHub Releases
.\.venv\Scripts\python.exe main.py --version       # Show version
```

## Build Standalone `.exe` & Run Unit Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe build_exe.py
```

## Standalone Android App (`android_app/` — No PC Needed)

A native Kotlin Android companion (`Discord-RPC-Mobile.apk` in **Releases**) lets you broadcast live Discord Rich Presence directly from your Android phone when away from your PC:
- **Zero-lag Foreground Game Detection** via `UsageStatsManager` + automatic Google Play Store icon resolution (`mp:external`).
- **Optional On-Device PUBG Mobile 8-Stage OCR** powered by Google ML Kit + `MediaProjection` (off by default to preserve battery & FPS).
- Build from source:
  ```powershell
  cd android_app
  gradle assembleRelease
  ```
