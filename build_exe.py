"""Build the standalone Windows executable (`dist/Discord-RPC-Android.exe`) using native Rust (`cargo build --release`)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent
RUST_DIR = ROOT_DIR / "rust_app"
EMBEDDED_DIR = RUST_DIR / "embedded"


def _ensure_rust_embedded_assets() -> None:
    EMBEDDED_DIR.mkdir(parents=True, exist_ok=True)

    det_dst = EMBEDDED_DIR / "PP-OCRv6_det_tiny.onnx"
    rec_dst = EMBEDDED_DIR / "latin_PP-OCRv5_rec_mobile.onnx"
    ort_dst = EMBEDDED_DIR / "onnxruntime.dll"
    ico_dst = EMBEDDED_DIR / "app_icon.ico"

    if not det_dst.is_file() or not rec_dst.is_file():
        import rapidocr

        rapidocr_dir = Path(rapidocr.__file__).resolve().parent
        models_dir = rapidocr_dir / "models"
        shutil.copy2(models_dir / "PP-OCRv6_det_tiny.onnx", det_dst)
        shutil.copy2(models_dir / "latin_PP-OCRv5_rec_mobile.onnx", rec_dst)

    if not ort_dst.is_file():
        import onnxruntime

        ort_capi = Path(onnxruntime.__file__).resolve().parent / "capi" / "onnxruntime.dll"
        shutil.copy2(ort_capi, ort_dst)

    if not ico_dst.is_file():
        src_ico = ROOT_DIR / "assets" / "app_icon.ico"
        if src_ico.is_file():
            shutil.copy2(src_ico, ico_dst)
        else:
            from core.app_icon import ensure_ico_file

            ensure_ico_file(ico_dst)


def _augmented_env() -> dict[str, str]:
    env = os.environ.copy()
    extra_paths: list[str] = []

    cargo_bin = Path.home() / ".cargo" / "bin"
    if cargo_bin.is_dir():
        extra_paths.append(str(cargo_bin))

    winlibs_root = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "WinLibs"
    if winlibs_root.is_dir():
        for gcc in winlibs_root.rglob("gcc.exe"):
            extra_paths.append(str(gcc.parent))
            break

    if extra_paths:
        env["PATH"] = os.pathsep.join(extra_paths + [env.get("PATH", "")])
    return env


def main() -> int:
    _ensure_rust_embedded_assets()
    env = _augmented_env()

    cargo_exe = shutil.which("cargo", path=env.get("PATH")) or "cargo"
    print("[*] Building native Rust Discord-RPC-Android.exe (release, LTO, stripped)...")
    subprocess.run([cargo_exe, "build", "--release"], cwd=RUST_DIR, env=env, check=True)

    built_exe = RUST_DIR / "target" / "release" / "Discord-RPC-Android.exe"
    if not built_exe.is_file():
        raise FileNotFoundError(f"Expected release binary not found: {built_exe}")

    dist_dir = ROOT_DIR / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    out_exe = dist_dir / "Discord-RPC-Android.exe"
    shutil.copy2(built_exe, out_exe)

    size_mb = out_exe.stat().st_size / (1024 * 1024)
    print(f"[+] Build succeeded: {out_exe} ({size_mb:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
