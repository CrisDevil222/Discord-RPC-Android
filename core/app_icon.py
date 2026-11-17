"""App icon generation and cached rounded game artwork helpers for GUI & System Tray."""

from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path
from typing import Optional

import requests
from PIL import Image, ImageDraw

from core.config import BASE_DIR, resolve_resource_path


def _round_corners(img: Image.Image, radius: int) -> Image.Image:
    rgba = img.convert("RGBA")
    mask = Image.new("L", rgba.size, 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle([(0, 0), rgba.size], radius=radius, fill=255)
    rgba.putalpha(mask)
    return rgba


def create_brand_icon_image(size: int = 256) -> Image.Image:
    """Draw a high-resolution Discord-Blurple + Android gamepad badge icon."""
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    pad = max(2, size // 32)
    bg_radius = int(size * 0.24)
    draw.rounded_rectangle(
        [(pad, pad), (size - pad, size - pad)],
        radius=bg_radius,
        fill=(88, 101, 242, 255),
    )

    # Subtle inner highlight ring
    inset = max(4, size // 16)
    draw.rounded_rectangle(
        [(inset, inset), (size - inset, size - inset)],
        radius=max(4, bg_radius - inset // 2),
        outline=(140, 152, 255, 95),
        width=max(2, size // 48),
    )

    # Stylized Android dome + gamepad controller silhouette in crisp white
    cx, cy = size // 2, int(size * 0.54)
    body_w = int(size * 0.54)
    body_h = int(size * 0.36)
    x1, y1 = cx - body_w // 2, cy - body_h // 2
    x2, y2 = cx + body_w // 2, cy + body_h // 2
    draw.rounded_rectangle([(x1, y1), (x2, y2)], radius=body_h // 2, fill=(255, 255, 255, 255))

    # Android antennas above controller dome
    ant_w = max(2, size // 28)
    draw.line(
        [(cx - int(size * 0.14), y1 + int(size * 0.03)), (cx - int(size * 0.21), y1 - int(size * 0.12))],
        fill=(61, 220, 132, 255),
        width=ant_w,
    )
    draw.line(
        [(cx + int(size * 0.14), y1 + int(size * 0.03)), (cx + int(size * 0.21), y1 - int(size * 0.12))],
        fill=(61, 220, 132, 255),
        width=ant_w,
    )

    # D-pad on left + two accent buttons on right
    d_x = cx - int(size * 0.14)
    arm = max(3, int(size * 0.065))
    thick = max(2, int(size * 0.036))
    draw.rectangle([(d_x - arm, cy - thick // 2), (d_x + arm, cy + thick // 2)], fill=(88, 101, 242, 255))
    draw.rectangle([(d_x - thick // 2, cy - arm), (d_x + thick // 2, cy + arm)], fill=(88, 101, 242, 255))

    btn_r = max(2, int(size * 0.04))
    draw.ellipse(
        [(cx + int(size * 0.10) - btn_r, cy - int(size * 0.04) - btn_r), (cx + int(size * 0.10) + btn_r, cy - int(size * 0.04) + btn_r)],
        fill=(35, 165, 90, 255),
    )
    draw.ellipse(
        [(cx + int(size * 0.17) - btn_r, cy + int(size * 0.03) - btn_r), (cx + int(size * 0.17) + btn_r, cy + int(size * 0.03) + btn_r)],
        fill=(240, 178, 50, 255),
    )
    return canvas


def ensure_ico_file(ico_path: Path | None = None) -> Path:
    """Create or load the application .ico file for window / PyInstaller executable icons."""
    if ico_path is None:
        existing = resolve_resource_path(Path("assets") / "app_icon.ico")
        if existing.is_file():
            return existing
        ico_path = BASE_DIR / "assets" / "app_icon.ico"

    if not ico_path.is_file():
        ico_path.parent.mkdir(parents=True, exist_ok=True)
        base = create_brand_icon_image(256)
        base.save(
            ico_path,
            format="ICO",
            sizes=[(256, 256), (128, 128), (64, 64), (32, 32), (16, 16)],
        )
    return ico_path


def load_game_icon_image(
    url: str,
    size: int = 72,
    cache_dir: Path | None = None,
) -> Image.Image:
    """Download/cache a Play Store icon URL or fall back to the stylized brand icon."""
    fallback = create_brand_icon_image(size)
    if not url or not url.startswith(("http://", "https://")):
        return fallback

    icons_dir = cache_dir or (BASE_DIR / "cache" / "icons")
    icons_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    cached_file = icons_dir / f"{digest}.png"

    try:
        if cached_file.is_file():
            img = Image.open(cached_file).convert("RGBA")
        else:
            resp = requests.get(url, timeout=5.0)
            resp.raise_for_status()
            img = Image.open(BytesIO(resp.content)).convert("RGBA")
            img.save(cached_file, format="PNG")
        img = img.resize((size, size), Image.Resampling.LANCZOS)
        return _round_corners(img, radius=max(8, size // 5))
    except Exception:
        return fallback
