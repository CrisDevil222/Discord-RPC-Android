"""Interactive screenshot capture, ROI calibration, and offline OCR testing tool."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.adb_client import AdbClient  # noqa: E402
from core.config import load_config  # noqa: E402
from core.metadata_resolver import GameMetadata  # noqa: E402
from core.vision import VisionEngine, crop_roi  # noqa: E402
from detectors import create_detector  # noqa: E402


def cmd_capture(name: str) -> int:
    cfg = load_config()
    adb = AdbClient(
        adb_path=cfg.adb_path,
        connection_mode=cfg.connection_mode,
        phone_ip=cfg.phone_ip,
        phone_port=cfg.phone_port,
    )
    frame = adb.capture_screen_bgr()
    if frame is None:
        print("[-] Không chụp được màn hình. Kiểm tra lại kết nối ADB.")
        return 1

    out_dir = ROOT_DIR / "captures"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{name}.png"
    cv2.imwrite(str(out_path), frame)
    h, w = frame.shape[:2]
    print(f"[+] Đã lưu screenshot ({w}x{h}) tại: {out_path}")
    return 0


def cmd_roi(image_path: Path, profile_name: str, roi_key: str) -> int:
    img = cv2.imread(str(image_path))
    if img is None:
        print(f"[-] Không đọc được ảnh: {image_path}")
        return 1

    profile_path = ROOT_DIR / "profiles" / f"{profile_name}.json"
    if not profile_path.exists():
        print(f"[-] Không tìm thấy profile: {profile_path}")
        return 1

    h, w = img.shape[:2]
    # Scale down preview window for high-res screens while keeping original normalized coords exact
    scale = min(1.0, 1440.0 / max(w, h))
    preview = cv2.resize(img, (int(w * scale), int(h * scale))) if scale < 1.0 else img

    print(f"[*] Kéo chọn vùng '{roi_key}', sau đó nhấn ENTER hoặc SPACE để lưu (ESC để hủy).")
    box = cv2.selectROI(f"Select ROI: {roi_key}", preview, showCrosshair=True, fromCenter=False)
    cv2.destroyAllWindows()

    x, y, bw, bh = box
    if bw <= 0 or bh <= 0:
        print("[-] Đã hủy chọn ROI.")
        return 1

    pw, ph = preview.shape[1], preview.shape[0]
    norm = [
        round(x / pw, 4),
        round(y / ph, 4),
        round((x + bw) / pw, 4),
        round((y + bh) / ph, 4),
    ]

    with profile_path.open("r", encoding="utf-8") as handle:
        profile = json.load(handle)

    profile.setdefault("rois", {})[roi_key] = norm
    profile["calibrated"] = True
    profile["reference_resolution"] = [w, h]

    with profile_path.open("w", encoding="utf-8") as handle:
        json.dump(profile, handle, ensure_ascii=False, indent=2)

    print(f"[+] Đã lưu {roi_key} = {norm} vào {profile_path}")
    return 0


def cmd_template(image_path: Path, out_path: Path) -> int:
    img = cv2.imread(str(image_path))
    if img is None:
        print(f"[-] Không đọc được ảnh: {image_path}")
        return 1

    h, w = img.shape[:2]
    scale = min(1.0, 1440.0 / max(w, h))
    preview = cv2.resize(img, (int(w * scale), int(h * scale))) if scale < 1.0 else img

    print("[*] Kéo chọn vùng template cần cắt, nhấn ENTER/SPACE để lưu.")
    box = cv2.selectROI("Select Template", preview, showCrosshair=True, fromCenter=False)
    cv2.destroyAllWindows()

    x, y, bw, bh = box
    if bw <= 0 or bh <= 0:
        print("[-] Đã hủy.")
        return 1

    rx1, ry1 = int(x / scale), int(y / scale)
    rx2, ry2 = int((x + bw) / scale), int((y + bh) / scale)
    crop = img[ry1:ry2, rx1:rx2]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_path), crop)
    print(f"[+] Đã lưu template tại: {out_path}")
    return 0


def cmd_test(image_path: Path, profile_name: str, detector_type: str) -> int:
    img = cv2.imread(str(image_path))
    if img is None:
        print(f"[-] Không đọc được ảnh: {image_path}")
        return 1

    vision = VisionEngine(ocr_lang=load_config().vision.ocr_lang)
    meta = GameMetadata(
        package=f"test.{profile_name}",
        name=profile_name.replace("_", " ").title(),
        is_game=True,
        detector=detector_type,
        profile=profile_name,
    )
    detector = create_detector(meta, vision=vision)

    print("=== Kết quả OCR từng ROI ===")
    for roi_key, roi_val in detector.profile.get("rois", {}).items():
        crop = crop_roi(img, roi_val)
        text = vision.read_text(crop, preprocess_mode="bright_text")
        print(f"  - {roi_key}: {text!r}")

    out = detector.analyze(img, meta, device_tag="TestDevice • 90%")
    print("\n=== Kết quả Discord RPC ===")
    print(f"  details: {out.details}")
    print(f"  state  : {out.state}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Tool chụp ảnh mẫu, căn chỉnh ROI và test OCR")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_cap = sub.add_parser("capture", help="Chụp màn hình điện thoại qua ADB vào captures/")
    p_cap.add_argument("name", help="Tên file (vd: pubg_lobby, pubg_loading, lq_rank)")

    p_roi = sub.add_parser("roi", help="Kéo chọn vùng ROI và lưu vào profiles/<profile>.json")
    p_roi.add_argument("image", type=Path, help="Đường dẫn ảnh screenshot")
    p_roi.add_argument("profile", help="Tên profile (vd: pubg_mobile, lien_quan)")
    p_roi.add_argument("roi_key", help="Tên khóa ROI (vd: lobby_mode_card, rank_text)")

    p_tmpl = sub.add_parser("template", help="Cắt ảnh mẫu template để so khớp icon/nút")
    p_tmpl.add_argument("image", type=Path, help="Đường dẫn ảnh screenshot")
    p_tmpl.add_argument("out_path", type=Path, help="Nơi lưu template (vd: assets/templates/lien_quan/ranks/Cao_Thu.png)")

    p_test = sub.add_parser("test", help="Chạy thử OCR + Detector trên 1 ảnh screenshot")
    p_test.add_argument("image", type=Path, help="Đường dẫn ảnh screenshot")
    p_test.add_argument("profile", help="Tên profile (vd: pubg_mobile, lien_quan)")
    p_test.add_argument("--detector", default="pubg_mobile", choices=["pubg_mobile", "moba", "generic"])

    args = parser.parse_args()
    if args.cmd == "capture":
        return cmd_capture(args.name)
    if args.cmd == "roi":
        return cmd_roi(args.image, args.profile, args.roi_key)
    if args.cmd == "template":
        return cmd_template(args.image, args.out_path)
    if args.cmd == "test":
        return cmd_test(args.image, args.profile, args.detector)
    return 1


if __name__ == "__main__":
    sys.exit(main())
