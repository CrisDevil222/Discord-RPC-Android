"""Passive game screen & mode collector: records unique screens and OCR text while you browse menus."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.adb_client import AdbClient  # noqa: E402
from core.config import GameRegistry, load_config  # noqa: E402
from core.metadata_resolver import MetadataResolver  # noqa: E402
from core.screen_grabber import ScreenGrabber  # noqa: E402
from core.vision import VisionEngine, crop_roi, is_landscape  # noqa: E402
from detectors import create_detector  # noqa: E402


def compute_ui_signature(frame: np.ndarray) -> np.ndarray:
    """Build a compact grayscale signature focused on UI borders (top, bottom, left)."""
    top = crop_roi(frame, [0.0, 0.0, 1.0, 0.22])
    bottom = crop_roi(frame, [0.0, 0.65, 1.0, 1.0])
    left = crop_roi(frame, [0.0, 0.22, 0.26, 0.65])

    top_r = cv2.resize(cv2.cvtColor(top, cv2.COLOR_BGR2GRAY), (96, 20))
    bot_r = cv2.resize(cv2.cvtColor(bottom, cv2.COLOR_BGR2GRAY), (96, 24))
    left_r = cv2.resize(cv2.cvtColor(left, cv2.COLOR_BGR2GRAY), (24, 44))
    return np.concatenate([top_r.ravel(), bot_r.ravel(), left_r.ravel()])


def frames_differ(sig_a: Optional[np.ndarray], sig_b: np.ndarray, threshold: float = 4.5) -> bool:
    """Return True when two UI signatures differ enough to indicate a new screen or mode."""
    if sig_a is None or sig_a.shape != sig_b.shape:
        return True
    diff = float(np.abs(sig_a.astype(np.int16) - sig_b.astype(np.int16)).mean())
    return diff >= threshold


def _extract_screen_notes(
    frame: np.ndarray,
    vision: VisionEngine,
    detector_rois: dict[str, list[float]],
) -> dict[str, Any]:
    roi_texts: dict[str, str] = {}
    for key, roi in detector_rois.items():
        crop = crop_roi(frame, roi)
        txt = vision.read_text(crop, preprocess_mode="bright_text")
        if not txt:
            txt = vision.read_text(crop, preprocess_mode="default")
        if txt:
            roi_texts[key] = txt

    top_banner = vision.read_text(crop_roi(frame, [0.0, 0.0, 0.65, 0.16]), preprocess_mode="bright_text")
    bottom_bar = vision.read_text(crop_roi(frame, [0.0, 0.65, 1.0, 1.0]), preprocess_mode="bright_text")
    return {
        "roi_texts": roi_texts,
        "top_banner": top_banner,
        "bottom_bar": bottom_bar,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Ghi nhận thụ động các chế độ & màn hình game khi bạn tự lướt menu (không tự bấm)"
    )
    parser.add_argument("--interval", type=float, default=1.5, help="Chu kỳ kiểm tra khung hình (giây)")
    parser.add_argument("--duration", type=float, default=0.0, help="Tự dừng sau N giây (0 = chạy tới khi Ctrl+C)")
    parser.add_argument("--diff-thresh", type=float, default=4.5, help="Ngưỡng thay đổi giao diện để chụp mới")
    parser.add_argument("--capture-source", choices=["auto", "scrcpy", "adb"], default=None)
    parser.add_argument("--out-dir", type=Path, default=ROOT_DIR / "captures" / "discovered")
    args = parser.parse_args(argv)

    cfg = load_config()
    adb = AdbClient(
        adb_path=cfg.adb_path,
        connection_mode=cfg.connection_mode,
        phone_ip=cfg.phone_ip,
        phone_port=cfg.phone_port,
    )
    grabber = ScreenGrabber(
        adb=adb,
        mode=args.capture_source or cfg.vision.scrcpy.mode,
        scrcpy_path=cfg.vision.scrcpy.path,
        window_title=cfg.vision.scrcpy.window_title,
        auto_launch=False,
    )
    resolver = MetadataResolver(GameRegistry(), auto_detect_games=cfg.auto_detect_games)
    vision = VisionEngine(ocr_lang=cfg.vision.ocr_lang)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    report_path = args.out_dir / "report.json"

    known_games = adb.get_installed_game_packages()
    last_sigs: dict[str, np.ndarray] = {}
    detectors: dict[str, Any] = {}
    records: list[dict[str, Any]] = []
    start_ts = time.monotonic()

    print("[*] Chế độ quét thụ động ĐANG CHẠY (tuyệt đối không tự click màn hình).")
    print("[*] Hãy mở game trên điện thoại/scrcpy và tự bấm lướt qua các chế độ bạn muốn thu thập.")
    print(f"[*] Dữ liệu & báo cáo lưu tại: {args.out_dir}")
    print("[*] Nhấn Ctrl + C khi xong.\n")

    try:
        while True:
            if args.duration > 0 and (time.monotonic() - start_ts) >= args.duration:
                break

            snap = adb.get_device_snapshot()
            if snap is None or not snap.is_screen_on or not snap.foreground_package:
                time.sleep(args.interval)
                continue

            pkg = snap.foreground_package
            if pkg in cfg.ignore_packages:
                time.sleep(args.interval)
                continue

            meta = resolver.resolve(pkg, known_games)
            if not meta.is_game:
                time.sleep(args.interval)
                continue

            frame = grabber.capture()
            if frame is None or not is_landscape(frame):
                time.sleep(args.interval)
                continue

            sig = compute_ui_signature(frame)
            if not frames_differ(last_sigs.get(pkg), sig, threshold=args.diff_thresh):
                time.sleep(args.interval)
                continue

            last_sigs[pkg] = sig
            detector = detectors.get(pkg)
            if detector is None:
                detector = create_detector(meta, vision=vision)
                detectors[pkg] = detector

            out = detector.analyze(frame, meta, device_tag="")
            notes = _extract_screen_notes(frame, vision, detector.profile.get("rois", {}))

            idx = len(records) + 1
            pkg_dir = args.out_dir / pkg.replace(".", "_")
            pkg_dir.mkdir(parents=True, exist_ok=True)
            img_name = f"{idx:03d}_{time.strftime('%H%M%S')}.png"
            img_path = pkg_dir / img_name
            cv2.imwrite(str(img_path), frame)

            entry = {
                "index": idx,
                "package": pkg,
                "game_name": meta.name,
                "detector": meta.detector,
                "resolution": [int(frame.shape[1]), int(frame.shape[0])],
                "image": str(img_path.relative_to(ROOT_DIR)),
                "rpc_state": out.state,
                **notes,
            }
            records.append(entry)
            with report_path.open("w", encoding="utf-8") as handle:
                json.dump(records, handle, ensure_ascii=False, indent=2)

            print(
                f"[Ghi nhận #{idx:03d}] {meta.name} -> {img_name} | "
                f"RPC: {out.state!r} | Top: {notes['top_banner']!r}"
            )
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\n[*] Đã dừng quét thụ động.")

    print(f"[+] Tổng số màn hình đã ghi nhận: {len(records)}")
    print(f"[+] Báo cáo đầy đủ: {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
