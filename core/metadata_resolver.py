"""Game identification, Play Store metadata resolution, and local caching."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

from core.config import BASE_DIR, GameRegistry

try:
    from google_play_scraper import app as gp_app
except ImportError:  # pragma: no cover - optional fallback
    gp_app = None


@dataclass
class GameMetadata:
    """Resolved metadata and detector binding for an Android package."""

    package: str
    name: str
    is_game: bool
    icon_url: str = ""
    store_url: str = ""
    detector: str = "generic"
    profile: str = ""


class MetadataResolver:
    """Resolve Android package names to game metadata via games.json, dumpsys game, and Play Store."""

    def __init__(
        self,
        registry: GameRegistry,
        auto_detect_games: bool = True,
        country: str = "vn",
        lang: str = "vi",
        cache_dir: Path | None = None,
    ) -> None:
        self.registry = registry
        self.auto_detect_games = auto_detect_games
        self.country = country
        self.lang = lang
        self.cache_dir = cache_dir or (BASE_DIR / "cache")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_file = self.cache_dir / "app_metadata.json"
        self.unmapped_file = self.cache_dir / "unmapped_games.json"
        self._cache: dict[str, dict[str, Any]] = self._load_json(self.cache_file)
        self._unmapped: dict[str, dict[str, Any]] = self._load_json(self.unmapped_file)

    @staticmethod
    def _load_json(path: Path) -> dict[str, Any]:
        if not path.exists():
            return {}
        try:
            with path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    @staticmethod
    def _save_json(path: Path, data: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)

    def _fetch_play_store(self, package_id: str) -> Optional[dict[str, Any]]:
        if gp_app is None or not package_id:
            return None

        attempts = [(self.lang, self.country)]
        if self.country != "us":
            attempts.append(("en", "us"))

        for lang, country in attempts:
            try:
                info = gp_app(package_id, lang=lang, country=country)
                if isinstance(info, dict) and info.get("title"):
                    return info
            except Exception:
                continue
        return None

    def _get_or_fetch_store_record(self, lookup_pkg: str) -> dict[str, Any]:
        cached = self._cache.get(lookup_pkg)
        if isinstance(cached, dict):
            return cached

        info = self._fetch_play_store(lookup_pkg)
        if info:
            genre_id = str(info.get("genreId", "")).upper()
            record = {
                "title": str(info.get("title", lookup_pkg)),
                "icon": str(info.get("icon", "")),
                "url": str(info.get("url", "")),
                "genre_id": genre_id,
                "is_play_game": genre_id.startswith("GAME"),
            }
        else:
            record = {
                "title": "",
                "icon": "",
                "url": "",
                "genre_id": "",
                "is_play_game": False,
                "not_found": True,
            }

        self._cache[lookup_pkg] = record
        self._save_json(self.cache_file, self._cache)
        return record

    def resolve(self, package_name: str, known_game_packages: set[str] | None = None) -> GameMetadata:
        """Resolve an Android package into GameMetadata."""
        known_games = known_game_packages or set()
        custom = self.registry.get(package_name)

        if custom is not None:
            image = str(custom.get("image", "")).strip()
            play_id = str(custom.get("play_store_id", package_name)).strip()
            store_url = ""
            if not image and play_id:
                record = self._get_or_fetch_store_record(play_id)
                image = record.get("icon", "")
                store_url = record.get("url", "")
            elif play_id and play_id in self._cache:
                store_url = self._cache[play_id].get("url", "")

            return GameMetadata(
                package=package_name,
                name=str(custom.get("name", package_name)),
                is_game=True,
                icon_url=image,
                store_url=store_url,
                detector=str(custom.get("detector", "generic")),
                profile=str(custom.get("profile", "")),
            )

        if not self.auto_detect_games:
            return GameMetadata(package=package_name, name=package_name, is_game=False)

        in_game_manager = package_name in known_games
        record = self._get_or_fetch_store_record(package_name)
        is_game = bool(record.get("is_play_game")) or in_game_manager

        if not is_game:
            return GameMetadata(package=package_name, name=package_name, is_game=False)

        title = str(record.get("title") or "").strip()
        if not title:
            title = package_name.split(".")[-1].replace("_", " ").title()
            if package_name not in self._unmapped:
                self._unmapped[package_name] = {
                    "name": title,
                    "detector": "generic",
                    "image": "",
                    "play_store_id": "",
                }
                self._save_json(self.unmapped_file, self._unmapped)

        return GameMetadata(
            package=package_name,
            name=title,
            is_game=True,
            icon_url=str(record.get("icon", "")),
            store_url=str(record.get("url", "")),
            detector="generic",
            profile="",
        )

    def dump_unmapped_summary(self) -> dict[str, Any]:
        return asdict if False else dict(self._unmapped)
