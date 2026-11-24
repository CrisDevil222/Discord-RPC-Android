"""Application metadata and semantic version helpers."""

from __future__ import annotations

import re


APP_NAME = "Discord RPC Android"
APP_ID = "DiscordRPCAndroid"
APP_VERSION = "2.3.3"
APP_PUBLISHER = "CrisDevil222"
GITHUB_REPO = "CrisDevil222/Discord-RPC-Android"
EXE_ASSET_NAME = "Discord-RPC-Android.exe"

_SEMVER_RE = re.compile(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?")


def parse_version(version_str: str) -> tuple[int, int, int]:
    """Parse a version/tag string like 'v2.2.0' or '2.1' into a comparable 3-tuple."""
    match = _SEMVER_RE.search(version_str or "")
    if not match:
        return (0, 0, 0)
    major = int(match.group(1) or 0)
    minor = int(match.group(2) or 0)
    patch = int(match.group(3) or 0)
    return (major, minor, patch)


def is_newer_version(latest_tag: str, current_version: str = APP_VERSION) -> bool:
    """Return True when `latest_tag` is strictly newer than `current_version`."""
    return parse_version(latest_tag) > parse_version(current_version)
