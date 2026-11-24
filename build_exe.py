"""Build a standalone Windows executable (`dist/Discord-RPC-Android.exe`) with PyInstaller."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent


def main() -> int:
    import rapidocr

    rapidocr_dir = Path(rapidocr.__file__).resolve().parent
    models_dir = rapidocr_dir / "models"
    det_model = models_dir / "PP-OCRv6_det_tiny.onnx"
    rec_model = models_dir / "latin_PP-OCRv5_rec_mobile.onnx"

    if not det_model.is_file() or not rec_model.is_file():
        print("[*] Đang tải sẵn 2 model OCR nhẹ (~9.7 MB) trước khi đóng gói...")
        from core.vision import VisionEngine

        ocr = VisionEngine()._get_ocr()
        if ocr is not None:
            if hasattr(ocr, "_load_det_model"):
                ocr._load_det_model()
            if hasattr(ocr, "_load_rec_model"):
                ocr._load_rec_model()

    from core.app_icon import ensure_ico_file

    ico_path = ensure_ico_file(ROOT_DIR / "assets" / "app_icon.ico")

    sep = os.pathsep
    add_data: list[tuple[Path, str]] = [
        (ROOT_DIR / "games.json", "."),
        (ROOT_DIR / "config.example.json", "."),
        (ROOT_DIR / "profiles", "profiles"),
        (rapidocr_dir / "config.yaml", "rapidocr"),
        (rapidocr_dir / "default_models.yaml", "rapidocr"),
        (det_model, "rapidocr/models"),
        (rec_model, "rapidocr/models"),
    ]
    assets_dir = ROOT_DIR / "assets"
    if assets_dir.is_dir() and any(assets_dir.rglob("*")):
        add_data.append((assets_dir, "assets"))

    cmd: list[str] = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        f"--icon={ico_path}",
        "--name=Discord-RPC-Android",
        "--collect-all=onnxruntime",
        "--collect-all=cv2",
        "--collect-all=customtkinter",
        "--collect-submodules=pystray",
        "--collect-submodules=PIL",
        "--collect-submodules=darkdetect",
        "--collect-submodules=rapidocr",
        "--collect-submodules=pypresence",
        "--collect-submodules=google_play_scraper",
        "--collect-submodules=detectors",
        "--collect-submodules=core",
        "--collect-submodules=omegaconf",
        "--collect-submodules=shapely",
        "--collect-submodules=rapidfuzz",
    ]
    for src, dst in add_data:
        if not src.exists():
            raise FileNotFoundError(f"Thiếu tài nguyên cần đóng gói: {src}")
        cmd.append(f"--add-data={src}{sep}{dst}")

    cmd.append(str(ROOT_DIR / "main.py"))

    print("[*] Đang đóng gói Discord-RPC-Android.exe...")
    subprocess.run(cmd, cwd=ROOT_DIR, check=True)
    out_exe = ROOT_DIR / "dist" / "Discord-RPC-Android.exe"
    size_mb = out_exe.stat().st_size / (1024 * 1024)
    print(f"[+] Đóng gói thành công: {out_exe} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
