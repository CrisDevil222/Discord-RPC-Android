use crate::config::{base_dir, GameRegistry};
use once_cell::sync::Lazy;
use regex::Regex;
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::PathBuf;
use std::time::Duration;

#[allow(dead_code)]
#[derive(Debug, Clone)]
pub struct GameMetadata {
    pub package: String,
    pub name: String,
    pub is_game: bool,
    pub icon_url: String,
    pub store_url: String,
    pub detector: String,
    pub profile: String,
    pub client_id: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
struct StoreRecord {
    title: String,
    icon: String,
    url: String,
    genre_id: String,
    is_play_game: bool,
    #[serde(default)]
    not_found: bool,
}

static OG_IMAGE_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r#"<meta\s+property="og:image"\s+content="([^"]+)""#).unwrap());
static OG_TITLE_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r#"<meta\s+property="og:title"\s+content="([^"]+)""#).unwrap());
static GENRE_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r#""applicationCategory"\s*:\s*"(GAME[^"]*)""#).unwrap());

pub struct MetadataResolver {
    pub registry: GameRegistry,
    pub auto_detect_games: bool,
    pub country: String,
    pub lang: String,
    cache_file: PathBuf,
    unmapped_file: PathBuf,
    cache: HashMap<String, StoreRecord>,
    unmapped: HashMap<String, serde_json::Value>,
}

impl MetadataResolver {
    pub fn new(
        registry: GameRegistry,
        auto_detect_games: bool,
        country: &str,
        lang: &str,
        cache_dir: Option<PathBuf>,
    ) -> Self {
        let dir = cache_dir.unwrap_or_else(|| base_dir().join("cache"));
        let _ = fs::create_dir_all(&dir);
        let cache_file = dir.join("app_metadata.json");
        let unmapped_file = dir.join("unmapped_games.json");
        let cache = fs::read_to_string(&cache_file)
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_default();
        let unmapped = fs::read_to_string(&unmapped_file)
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_default();

        Self {
            registry,
            auto_detect_games,
            country: country.to_string(),
            lang: lang.to_string(),
            cache_file,
            unmapped_file,
            cache,
            unmapped,
        }
    }

    fn save_cache(&self) {
        if let Ok(json) = serde_json::to_string_pretty(&self.cache) {
            let _ = fs::write(&self.cache_file, json);
        }
    }

    fn fetch_play_store(&self, package_id: &str) -> Option<StoreRecord> {
        if package_id.trim().is_empty() {
            return None;
        }
        let mut attempts = vec![(self.lang.as_str(), self.country.as_str())];
        if self.country != "us" {
            attempts.push(("en", "us"));
        }

        for (hl, gl) in attempts {
            let url = format!(
                "https://play.google.com/store/apps/details?id={}&hl={}&gl={}",
                package_id, hl, gl
            );
            let agent = ureq::AgentBuilder::new()
                .timeout_connect(Duration::from_secs(5))
                .timeout_read(Duration::from_secs(5))
                .build();

            let Ok(resp) = agent
                .get(&url)
                .set(
                    "User-Agent",
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
                )
                .call()
            else {
                continue;
            };

            if resp.status() != 200 {
                continue;
            }
            let Ok(html) = resp.into_string() else {
                continue;
            };

            let icon = OG_IMAGE_RE
                .captures(&html)
                .map(|c| c[1].to_string())
                .unwrap_or_default();
            let raw_title = OG_TITLE_RE
                .captures(&html)
                .map(|c| c[1].to_string())
                .unwrap_or_default();
            let title = raw_title
                .split(" - Apps on Google Play")
                .next()
                .unwrap_or(&raw_title)
                .split(" - Ứng dụng trên Google Play")
                .next()
                .unwrap_or(&raw_title)
                .trim()
                .to_string();

            if title.is_empty() {
                continue;
            }

            let genre_id = GENRE_RE
                .captures(&html)
                .map(|c| c[1].to_uppercase())
                .unwrap_or_else(|| {
                    if html.contains("GAME_") {
                        "GAME".into()
                    } else {
                        String::new()
                    }
                });
            let is_play_game = genre_id.starts_with("GAME");

            return Some(StoreRecord {
                title,
                icon,
                url,
                genre_id,
                is_play_game,
                not_found: false,
            });
        }
        None
    }

    fn get_or_fetch_store_record(&mut self, lookup_pkg: &str) -> StoreRecord {
        if let Some(rec) = self.cache.get(lookup_pkg) {
            return rec.clone();
        }
        let rec = self.fetch_play_store(lookup_pkg).unwrap_or(StoreRecord {
            not_found: true,
            ..Default::default()
        });
        self.cache.insert(lookup_pkg.to_string(), rec.clone());
        self.save_cache();
        rec
    }

    pub fn resolve(
        &mut self,
        package_name: &str,
        known_games: &HashSet<String>,
    ) -> GameMetadata {
        if let Some(custom) = self.registry.get(package_name) {
            let mut image = custom.image.trim().to_string();
            let play_id = if custom.play_store_id.trim().is_empty() {
                package_name.to_string()
            } else {
                custom.play_store_id.trim().to_string()
            };
            let mut store_url = String::new();

            if image.is_empty() && !play_id.is_empty() {
                let rec = self.get_or_fetch_store_record(&play_id);
                image = rec.icon;
                store_url = rec.url;
            } else if let Some(cached) = self.cache.get(&play_id) {
                store_url = cached.url.clone();
            }

            let name = if custom.name.trim().is_empty() {
                package_name.to_string()
            } else {
                custom.name
            };
            let detector = if custom.detector.trim().is_empty() {
                "generic".to_string()
            } else {
                custom.detector
            };

            return GameMetadata {
                package: package_name.to_string(),
                name,
                is_game: true,
                icon_url: image,
                store_url,
                detector,
                profile: custom.profile,
                client_id: custom.client_id,
            };
        }

        if !self.auto_detect_games {
            return GameMetadata {
                package: package_name.to_string(),
                name: package_name.to_string(),
                is_game: false,
                icon_url: String::new(),
                store_url: String::new(),
                detector: "generic".into(),
                profile: String::new(),
                client_id: String::new(),
            };
        }

        let in_game_manager = known_games.contains(package_name);
        let rec = self.get_or_fetch_store_record(package_name);
        let is_game = rec.is_play_game || in_game_manager;
        if !is_game {
            return GameMetadata {
                package: package_name.to_string(),
                name: package_name.to_string(),
                is_game: false,
                icon_url: String::new(),
                store_url: String::new(),
                detector: "generic".into(),
                profile: String::new(),
                client_id: String::new(),
            };
        }

        let mut title = rec.title.trim().to_string();
        if title.is_empty() {
            let tail = package_name.rsplit('.').next().unwrap_or(package_name);
            title = tail
                .replace('_', " ")
                .split_whitespace()
                .map(|w| {
                    let mut c = w.chars();
                    match c.next() {
                        Some(f) => f.to_uppercase().collect::<String>() + c.as_str(),
                        None => String::new(),
                    }
                })
                .collect::<Vec<_>>()
                .join(" ");

            if !self.unmapped.contains_key(package_name) {
                self.unmapped.insert(
                    package_name.to_string(),
                    serde_json::json!({
                        "name": title,
                        "detector": "generic",
                        "image": "",
                        "play_store_id": "",
                    }),
                );
                if let Ok(json) = serde_json::to_string_pretty(&self.unmapped) {
                    let _ = fs::write(&self.unmapped_file, json);
                }
            }
        }

        GameMetadata {
            package: package_name.to_string(),
            name: title,
            is_game: true,
            icon_url: rec.icon,
            store_url: rec.url,
            detector: "generic".into(),
            profile: String::new(),
            client_id: String::new(),
        }
    }
}
