use crate::adb::BgrImage;
use crate::config::{base_dir, BUNDLED_PUBG_PROFILE_JSON};
use crate::i18n::{
    normalize_language, strip_accents, translate_playing_state, translate_pubg_event,
    translate_pubg_event_fallback, translate_pubg_map, translate_pubg_play_mode,
    translate_pubg_ranked, translate_pubg_scene, translate_pubg_team_fallback,
};
use crate::metadata::GameMetadata;
use crate::ocr::{
    contains_any_keyword, crop_roi, fuzzy_match_dict, partial_ratio, resize_bgr_bilinear, OcrBox,
    VisionEngine,
};
use once_cell::sync::Lazy;
use regex::Regex;
use serde::Deserialize;
use std::collections::HashMap;
use std::fs;

#[derive(Debug, Clone, Default)]
pub struct PresenceOutput {
    pub details: String,
    pub state: String,
    pub large_image: String,
    pub large_text: String,
    pub small_image: String,
    pub small_text: String,
    pub large_url: String,
    pub party_id: String,
    pub party_size: Option<[u32; 2]>,
    pub reset_timer: bool,
}

#[derive(Debug, Clone, Deserialize, Default)]
#[serde(default)]
struct TeamModeDef {
    max_size: u32,
    aliases: Vec<String>,
}

#[derive(Debug, Clone, Deserialize, Default)]
#[serde(default)]
struct PubgProfile {
    rois: HashMap<String, [f32; 4]>,
    maps: HashMap<String, Vec<String>>,
    play_modes: HashMap<String, Vec<String>>,
    team_modes: HashMap<String, TeamModeDef>,
    perspective_modes: Vec<String>,
    themed_events: HashMap<String, Vec<String>>,
    event_keywords: Vec<String>,
    launch_keywords: Vec<String>,
    mode_select_keywords: Vec<String>,
    match_settings_keywords: Vec<String>,
    lobby_start_keywords: Vec<String>,
    matchmaking_keywords: Vec<String>,
    lobby_keywords: Vec<String>,
    match_keywords: Vec<String>,
    match_countdown_keywords: Vec<String>,
    ban_pan_keywords: Vec<String>,
    loading_keywords: Vec<String>,
    result_button_keywords: Vec<String>,
    result_header_keywords: Vec<String>,
}

static SQUAD_COUNT_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"\b([1-4])\s*/\s*([1-4])\b").unwrap());
static MM_TIMER_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"(?:^|\s)(0\d\s*:\s*\d{2})\b").unwrap());
static LOADING_PCT_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"\b\d{1,3}\s*%").unwrap());
static VER_OR_DATE_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\b(?:20\d{2}[-/]\d{1,2}|\d+\.\d+\.\d+)\b").unwrap());
static TRAINING_TIMER_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"(?i)\b\d+\s*[gh]\s*\d+\s*[pm]\b").unwrap());
static RESULT_RANK_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"#\s*(\d{1,3})\b").unwrap());
static TEAM_DIGIT_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"\b(?:T\s*P\s*P|F\s*P\s*P|TPP|FPP|TP|FP)[^0-9A-Za-z]{0,12}(?:[0-9]{1,2}\s+)?[0-9]{0,2}([124])(?:\b|[^0-9]|$)").unwrap()
});
static AUTO_MATCH_NOISE_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"(?i)(?:tắt|bật|tat|bat)?\s*(?:lấp|lap|láp|lập)?\s*(?:đầy|day|đấy|đây|dy|bay)?\s*(?:đội|doi|đôi|dôi|b[oô]i|bor|dor)|auto[-\s]*matching").unwrap()
});
static DISTANCE_MARKER_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"(?i)^\d+\s*(?:m|km|ms|s|%|fps)\b").unwrap());
static UNRANKED_WORD_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"(?i)\bunranked\b").unwrap());
static RANKED_WORD_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"(?i)\branked\b").unwrap());

const LOBBY_WATERMARK_NOISE: &[&str] = &["kho đồ", "xưởng", "huyết sắc", "mùa giải"];
#[allow(dead_code)]
const RANKED_NOISE: &[&str] = &[
    "không xếp hạng",
    "khong xep hang",
    "khong xep",
    "không xếp",
    "unranked",
    "xếp hạng",
    "xep hang",
    "xp hang",
    "ranked",
];
const TEAMMATE_CONTROL_NOISE: &[&str] = &[
    "tự động",
    "tu dong",
    "tu bong",
    "tu oong",
    "ty dong",
    "nhảy",
    "nhay",
    "chạy",
    "liên tục",
    "bung dù",
    "độ cao",
    "tốc độ",
    "lần triệu hồi",
    "lan trieu",
    "km/giờ",
    "tất cả",
    "mét",
    "chiến đấu",
    "hộp đồ",
    "đã nhặt",
    "theo sau",
    "nhấn giữ",
];

fn kw_vec(slice: &[&str]) -> Vec<String> {
    slice.iter().map(|s| (*s).to_string()).collect()
}

fn detect_ranked_label(text: &str) -> Option<&'static str> {
    let unranked_kws = kw_vec(&[
        "không xếp hạng",
        "khong xep hang",
        "khong xep",
        "không xếp",
        "unranked",
    ]);
    if UNRANKED_WORD_RE.is_match(text) || contains_any_keyword(text, &unranked_kws, 74.0) {
        return Some("Unranked");
    }
    let ranked_kws = kw_vec(&["xếp hạng", "xep hang", "xp hang"]);
    if RANKED_WORD_RE.is_match(text) || contains_any_keyword(text, &ranked_kws, 76.0) {
        return Some("Ranked");
    }
    None
}

pub struct PubgMobileDetector {
    pub language: String,
    profile: PubgProfile,
    pub scene: String,
    pub play_mode: String,
    pub map_name: String,
    pub is_themed_event: bool,
    pub event_name: String,
    pub ranked_label: String,
    pub team_mode: String,
    pub max_team_size: u32,
    pub team_count: Option<u32>,
    pub perspective: String,
    pub result_placement: String,
    pub match_locked: bool,
    pending_team_mode: String,
    allow_instant_team_switch: bool,
    from_mode_select: bool,
    non_event_wm_streak: u32,
    pending_dynamic_event: String,
    watermark_settled: bool,
    in_match_tick: u32,
    is_training_grounds: bool,
    return_lobby_miss_streak: u32,
    team_count_samples: Vec<u32>,
    pending_team_count: Option<u32>,
    pending_team_count_streak: u32,
    team_count_locked: bool,
}

impl PubgMobileDetector {
    pub fn new(language: &str) -> Self {
        let user_prof_path = base_dir().join("profiles").join("pubg_mobile.json");
        let raw_json = if user_prof_path.is_file() {
            fs::read_to_string(&user_prof_path)
                .unwrap_or_else(|_| BUNDLED_PUBG_PROFILE_JSON.to_string())
        } else {
            BUNDLED_PUBG_PROFILE_JSON.to_string()
        };
        let profile: PubgProfile = serde_json::from_str(&raw_json).unwrap_or_default();

        Self {
            language: normalize_language(language).to_string(),
            profile,
            scene: "UNKNOWN".into(),
            play_mode: String::new(),
            map_name: String::new(),
            is_themed_event: false,
            event_name: String::new(),
            ranked_label: String::new(),
            team_mode: String::new(),
            max_team_size: 4,
            team_count: None,
            perspective: String::new(),
            result_placement: String::new(),
            match_locked: false,
            pending_team_mode: String::new(),
            allow_instant_team_switch: true,
            from_mode_select: false,
            non_event_wm_streak: 0,
            pending_dynamic_event: String::new(),
            watermark_settled: false,
            in_match_tick: 0,
            is_training_grounds: false,
            return_lobby_miss_streak: 0,
            team_count_samples: Vec::new(),
            pending_team_count: None,
            pending_team_count_streak: 0,
            team_count_locked: false,
        }
    }

    pub fn is_settled_in_match(&self) -> bool {
        self.scene == "IN_MATCH"
            && !self.map_name.is_empty()
            && self.watermark_settled
            && (self.team_mode == "Solo" || self.team_count_locked)
    }

    pub fn reset(&mut self) {
        self.scene = "UNKNOWN".into();
        self.play_mode.clear();
        self.map_name.clear();
        self.is_themed_event = false;
        self.event_name.clear();
        self.ranked_label.clear();
        self.team_mode.clear();
        self.max_team_size = 4;
        self.perspective.clear();
        self.result_placement.clear();
        self.match_locked = false;
        self.pending_team_mode.clear();
        self.allow_instant_team_switch = true;
        self.from_mode_select = false;
        self.non_event_wm_streak = 0;
        self.pending_dynamic_event.clear();
        self.watermark_settled = false;
        self.in_match_tick = 0;
        self.is_training_grounds = false;
        self.return_lobby_miss_streak = 0;
        self.reset_match_teammate_state();
    }

    fn reset_match_teammate_state(&mut self) {
        self.team_count = None;
        self.team_count_samples.clear();
        self.pending_team_count = None;
        self.pending_team_count_streak = 0;
        self.team_count_locked = false;
    }

    fn get_roi(&self, key: &str) -> Option<[f32; 4]> {
        self.profile.rois.get(key).copied()
    }

    pub fn analyze(
        &mut self,
        frame: Option<&BgrImage>,
        vision: Option<&mut VisionEngine>,
        meta: &GameMetadata,
        device_tag: &str,
    ) -> PresenceOutput {
        let prev_scene = self.scene.clone();
        if let (Some(img), Some(vis)) = (frame, vision) {
            if img.is_landscape() {
                self.update_state_from_frame(img, vis);
            }
        }

        let reset_timer = prev_scene != "IN_MATCH" && self.scene == "IN_MATCH";
        let state_text = self.format_state(device_tag);

        let mut party_id = String::new();
        let mut party_size = None;
        if matches!(self.scene.as_str(), "LOBBY" | "MATCHMAKING" | "IN_MATCH")
            && self.team_count.is_some()
            && self.max_team_size > 1
        {
            let tm = if self.team_mode.is_empty() {
                "team"
            } else {
                &self.team_mode
            };
            party_id = format!("{}-{}", meta.package, tm);
            party_size = Some([self.team_count.unwrap(), self.max_team_size]);
        }

        let display_map = if !self.map_name.is_empty() {
            translate_pubg_map(&self.map_name, &self.language)
        } else {
            String::new()
        };
        let display_play = if !self.play_mode.is_empty() {
            translate_pubg_play_mode(&self.play_mode, &self.language)
        } else {
            String::new()
        };
        let display_event = if !self.event_name.is_empty() {
            translate_pubg_event(&self.event_name, &self.language)
        } else {
            String::new()
        };

        let mut large_text = if !display_map.is_empty() {
            display_map.clone()
        } else if !display_play.is_empty() {
            display_play
        } else {
            meta.name.clone()
        };
        if !display_map.is_empty()
            && !display_event.is_empty()
            && !display_map
                .to_lowercase()
                .contains(&display_event.to_lowercase())
        {
            large_text = format!("{} - {}", display_map, display_event);
        }

        PresenceOutput {
            details: meta.name.clone(),
            state: state_text,
            large_image: meta.icon_url.clone(),
            large_text,
            small_image: String::new(),
            small_text: device_tag.to_string(),
            large_url: meta.store_url.clone(),
            party_id,
            party_size,
            reset_timer,
        }
    }

    fn update_state_from_frame(&mut self, frame: &BgrImage, vis: &mut VisionEngine) {
        if self.scene == "IN_MATCH" {
            let (is_match, pref_wm, is_train) = self.detect_match(frame, vis);
            if is_match {
                self.enter_match_frame(frame, vis, pref_wm, is_train);
                return;
            }
            if self.detect_match_results(frame, vis) {
                self.enter_results_scene();
                return;
            }
            let lk = self.detect_loading_kind(frame, vis);
            if !lk.is_empty() {
                self.enter_loading_scene(&lk);
                return;
            }
            let lb = self.detect_lobby_kind(frame, vis);
            if !lb.is_empty() {
                self.enter_lobby_scene(&lb, frame, vis);
                return;
            }
            if self.detect_mode_select(frame, vis) {
                self.enter_mode_select();
            }
            return;
        }

        if self.scene == "MATCH_RESULTS" {
            if self.detect_match_results(frame, vis) {
                self.enter_results_scene();
                return;
            }
            let lk = self.detect_loading_kind(frame, vis);
            if !lk.is_empty() {
                self.enter_loading_scene(&lk);
                return;
            }
            let lb = self.detect_lobby_kind(frame, vis);
            if !lb.is_empty() {
                self.enter_lobby_scene(&lb, frame, vis);
                return;
            }
            if self.detect_mode_select(frame, vis) {
                self.enter_mode_select();
                return;
            }
            let (is_match, pref_wm, is_train) = self.detect_match(frame, vis);
            if is_match {
                self.enter_match_frame(frame, vis, pref_wm, is_train);
            }
            return;
        }

        if matches!(self.scene.as_str(), "LOADING_MATCH" | "RETURNING_LOBBY") {
            let lk = self.detect_loading_kind(frame, vis);
            if !lk.is_empty() {
                self.enter_loading_scene(&lk);
                return;
            }
        }

        let lb = self.detect_lobby_kind(frame, vis);
        if !lb.is_empty() {
            self.enter_lobby_scene(&lb, frame, vis);
            return;
        }
        if self.detect_mode_select(frame, vis) {
            self.enter_mode_select();
            return;
        }
        let (is_match, pref_wm, is_train) = self.detect_match(frame, vis);
        if is_match {
            self.enter_match_frame(frame, vis, pref_wm, is_train);
            return;
        }
        if self.detect_match_results(frame, vis) {
            self.enter_results_scene();
            return;
        }
        let lk = self.detect_loading_kind(frame, vis);
        if !lk.is_empty() {
            self.enter_loading_scene(&lk);
            return;
        }
        if matches!(self.scene.as_str(), "UNKNOWN" | "LAUNCHING")
            && self.detect_launching(frame, vis)
        {
            self.scene = "LAUNCHING".into();
            return;
        }
        if self.scene == "RETURNING_LOBBY" {
            self.return_lobby_miss_streak += 1;
            if self.return_lobby_miss_streak >= 2 {
                self.return_lobby_miss_streak = 0;
                self.scene = "LOBBY".into();
            }
        }
    }

    fn enter_match_frame(
        &mut self,
        frame: &BgrImage,
        vis: &mut VisionEngine,
        prefetched_wm: Option<Vec<(String, f32)>>,
        is_training: bool,
    ) {
        if self.scene != "IN_MATCH" {
            self.reset_match_teammate_state();
            self.non_event_wm_streak = 0;
            self.pending_dynamic_event.clear();
            self.watermark_settled = false;
            self.in_match_tick = 0;
            self.result_placement.clear();
            self.is_training_grounds = is_training;
        }
        self.scene = "IN_MATCH".into();
        self.match_locked = true;
        self.from_mode_select = false;
        self.in_match_tick += 1;

        if is_training || self.is_training_grounds {
            self.is_training_grounds = true;
            self.play_mode = "Training".into();
            self.map_name = "Training Grounds".into();
            self.ranked_label.clear();
            self.event_name.clear();
            self.is_themed_event = false;
            self.team_mode.clear();
            self.team_count = None;
            self.perspective.clear();
            self.watermark_settled = true;
            self.team_count_locked = true;
            return;
        }

        if prefetched_wm.is_some() || !self.watermark_settled || (self.in_match_tick % 5 == 0) {
            self.read_match_watermark(frame, vis, prefetched_wm);
        }
        if !self.team_count_locked || (self.in_match_tick % 5 == 0) {
            self.read_match_teammates(frame, vis);
        }
    }

    fn enter_lobby_scene(&mut self, kind: &str, frame: &BgrImage, vis: &mut VisionEngine) {
        if !matches!(self.scene.as_str(), "LOBBY" | "MATCHMAKING") {
            self.reset_match_teammate_state();
            self.non_event_wm_streak = 0;
            self.pending_dynamic_event.clear();
            self.watermark_settled = false;
            self.in_match_tick = 0;
            self.is_training_grounds = false;
            self.result_placement.clear();
            if self.from_mode_select {
                self.allow_instant_team_switch = true;
                self.is_themed_event = false;
                self.event_name.clear();
            }
        }
        self.scene = kind.to_string();
        self.match_locked = false;
        self.read_lobby_details(frame, vis);
        self.from_mode_select = false;
    }

    fn enter_mode_select(&mut self) {
        if matches!(self.scene.as_str(), "IN_MATCH" | "MATCH_RESULTS") {
            self.reset_match_teammate_state();
            self.watermark_settled = false;
            self.in_match_tick = 0;
            self.is_training_grounds = false;
            self.result_placement.clear();
        }
        self.scene = "MODE_SELECT".into();
        self.match_locked = false;
        self.from_mode_select = true;
    }

    fn enter_results_scene(&mut self) {
        if self.scene != "MATCH_RESULTS" {
            self.reset_match_teammate_state();
            self.watermark_settled = false;
            self.in_match_tick = 0;
            self.is_training_grounds = false;
        }
        self.scene = "MATCH_RESULTS".into();
        self.match_locked = false;
    }

    fn enter_loading_scene(&mut self, kind: &str) {
        if self.scene == "IN_MATCH" {
            self.reset_match_teammate_state();
            self.watermark_settled = false;
            self.in_match_tick = 0;
            self.is_training_grounds = false;
        }
        if kind == "LOADING_MATCH" && self.from_mode_select {
            self.play_mode.clear();
            self.map_name.clear();
            self.event_name.clear();
            self.is_themed_event = false;
            self.ranked_label.clear();
            self.team_mode.clear();
            self.perspective.clear();
            self.from_mode_select = false;
        }
        if matches!(kind, "RETURNING_LOBBY" | "LAUNCHING") {
            self.result_placement.clear();
            if self.play_mode == "Training" || self.map_name == "Training Grounds" {
                self.play_mode.clear();
                self.map_name.clear();
            }
            self.reset_match_teammate_state();
        }
        self.return_lobby_miss_streak = 0;
        self.scene = kind.to_string();
    }

    fn detect_lobby_kind(&self, frame: &BgrImage, vis: &mut VisionEngine) -> String {
        let Some(roi) = self.get_roi("lobby_start_btn") else {
            return String::new();
        };
        let crop = crop_roi(frame, roi);
        let text = vis.read_text(&crop, 0.45, "bright_text");
        let low = text.to_lowercase();
        if LOADING_PCT_RE.is_match(&text)
            || low.contains("utc")
            || low.contains("hdr")
            || VER_OR_DATE_RE.is_match(&text)
        {
            return String::new();
        }

        if MM_TIMER_RE.is_match(&text)
            || contains_any_keyword(&text, &self.profile.matchmaking_keywords, 82.0)
        {
            return "MATCHMAKING".into();
        }

        let start_kws = if !self.profile.lobby_start_keywords.is_empty() {
            &self.profile.lobby_start_keywords
        } else {
            &self.profile.lobby_keywords
        };
        if contains_any_keyword(&text, start_kws, 82.0) {
            return "LOBBY".into();
        }
        String::new()
    }

    fn detect_launching(&self, frame: &BgrImage, vis: &mut VisionEngine) -> bool {
        if let Some(roi) = self.get_roi("launch_splash") {
            let crop = crop_roi(frame, roi);
            let mut txt = vis.read_text(&crop, 0.45, "default");
            if txt.is_empty() {
                txt = vis.read_text(&crop, 0.45, "bright_text");
            }
            if !txt.is_empty() {
                let low = txt.to_lowercase();
                if contains_any_keyword(&txt, &self.profile.launch_keywords, 80.0)
                    || (low.contains("pubg") && low.contains("mobile"))
                {
                    return true;
                }
            }
        }
        if let Some(roi) = self.get_roi("launch_status_bottom") {
            let txt = vis.read_text(&crop_roi(frame, roi), 0.45, "default");
            if !txt.is_empty() && contains_any_keyword(&txt, &self.profile.launch_keywords, 78.0) {
                return true;
            }
        }
        false
    }

    fn detect_mode_select(&self, frame: &BgrImage, vis: &mut VisionEngine) -> bool {
        if let Some(roi) = self.get_roi("mode_select_sidebar") {
            let crop = crop_roi(frame, roi);
            let mut txt = vis.read_text(&crop, 0.45, "default");
            if txt.is_empty() {
                txt = vis.read_text(&crop, 0.45, "bright_text");
            }
            if contains_any_keyword(&txt, &self.profile.mode_select_keywords, 82.0) {
                return true;
            }
        }
        if matches!(self.scene.as_str(), "LOBBY" | "MATCHMAKING" | "MODE_SELECT") {
            if let Some(roi) = self.get_roi("match_settings_header") {
                let txt = vis.read_text(&crop_roi(frame, roi), 0.45, "default");
                if !txt.is_empty()
                    && contains_any_keyword(&txt, &self.profile.match_settings_keywords, 80.0)
                {
                    return true;
                }
            }
        }
        false
    }

    fn ocr_watermark_lines(
        &self,
        frame: &BgrImage,
        vis: &mut VisionEngine,
    ) -> Vec<(String, f32)> {
        let Some(roi) = self.get_roi("match_map_watermark") else {
            return Vec::new();
        };
        let crop = crop_roi(frame, roi);
        if crop.is_empty() {
            return Vec::new();
        }

        let filter_lines = |boxes: Vec<OcrBox>| -> Vec<(String, f32)> {
            boxes
                .into_iter()
                .filter(|b| b.text.chars().filter(|c| c.is_alphanumeric()).count() >= 3)
                .map(|b| (b.text, b.score))
                .collect()
        };

        let mut lines = filter_lines(vis.read_boxes(&crop, 0.45, "bright_text"));
        let has_map = lines
            .iter()
            .any(|(t, _)| fuzzy_match_dict(t, &self.profile.maps, 84.0).is_some());
        if lines.is_empty() || !has_map {
            let def_lines = filter_lines(vis.read_boxes(&crop, 0.45, "default"));
            if def_lines
                .iter()
                .any(|(t, _)| fuzzy_match_dict(t, &self.profile.maps, 84.0).is_some())
            {
                return def_lines;
            }
            if lines.is_empty() {
                lines = def_lines;
            }
        }
        lines
    }

    fn detect_match(
        &self,
        frame: &BgrImage,
        vis: &mut VisionEngine,
    ) -> (bool, Option<Vec<(String, f32)>>, bool) {
        for key in ["match_alive", "match_alive_alt"] {
            let Some(roi) = self.get_roi(key) else {
                continue;
            };
            let crop = crop_roi(frame, roi);
            let mut txt = vis.read_text(&crop, 0.45, "default");
            if txt.is_empty() {
                txt = vis.read_text(&crop, 0.45, "bright_text");
            }
            if key == "match_alive" && TRAINING_TIMER_RE.is_match(&txt) {
                return (true, None, true);
            }
            if contains_any_keyword(&txt, &self.profile.match_keywords, 82.0) {
                return (true, None, false);
            }
        }

        let wm_lines = self.ocr_watermark_lines(frame, vis);
        if !wm_lines.is_empty() {
            let joined = wm_lines
                .iter()
                .map(|(t, _)| t.as_str())
                .collect::<Vec<_>>()
                .join(" ");
            if !contains_any_keyword(&joined, &kw_vec(LOBBY_WATERMARK_NOISE), 80.0)
                && fuzzy_match_dict(&joined, &self.profile.maps, 84.0).is_some()
            {
                return (true, Some(wm_lines), false);
            }
        }

        if matches!(self.scene.as_str(), "LOADING_MATCH" | "IN_MATCH") {
            for key in ["match_countdown", "match_assemble"] {
                if let Some(roi) = self.get_roi(key) {
                    let txt = vis.read_text(&crop_roi(frame, roi), 0.45, "default");
                    if !txt.is_empty()
                        && contains_any_keyword(&txt, &self.profile.match_countdown_keywords, 78.0)
                    {
                        return (true, None, false);
                    }
                }
            }
        }
        (false, None, false)
    }

    fn detect_match_results(&mut self, frame: &BgrImage, vis: &mut VisionEngine) -> bool {
        let mut btn_hit = false;
        if let Some(roi) = self.get_roi("result_action_btn") {
            let crop = crop_roi(frame, roi);
            let mut txt = vis.read_text(&crop, 0.45, "default");
            if txt.is_empty() {
                txt = vis.read_text(&crop, 0.45, "bright_text");
            }
            if !txt.is_empty()
                && contains_any_keyword(&txt, &self.profile.result_button_keywords, 82.0)
            {
                btn_hit = true;
            }
        }

        let mut header_hit = false;
        let mut header_text = String::new();
        if let Some(roi) = self.get_roi("result_header") {
            if btn_hit || matches!(self.scene.as_str(), "IN_MATCH" | "MATCH_RESULTS") {
                header_text = vis.read_text(&crop_roi(frame, roi), 0.45, "default");
                if !header_text.is_empty()
                    && contains_any_keyword(&header_text, &self.profile.result_header_keywords, 80.0)
                {
                    header_hit = true;
                }
            }
        }

        if !(btn_hit || header_hit) {
            return false;
        }

        if let Some(caps) = RESULT_RANK_RE.captures(&header_text) {
            if let Ok(n) = caps[1].parse::<u32>() {
                if (1..=100).contains(&n) {
                    self.result_placement = format!("#{}", n);
                }
            }
        }

        if self.map_name.is_empty() {
            if let Some(roi) = self.get_roi("result_mode_info") {
                let crop = crop_roi(frame, roi);
                let mut info = vis.read_text(&crop, 0.45, "default");
                if info.is_empty() {
                    info = vis.read_text(&crop, 0.45, "bright_text");
                }
                if !info.is_empty() {
                    self.parse_mode_text(&info, &[], false);
                }
            }
        }
        true
    }

    fn detect_loading_kind(&mut self, frame: &BgrImage, vis: &mut VisionEngine) -> String {
        let Some(roi) = self.get_roi("loading_header") else {
            return String::new();
        };
        let crop = crop_roi(frame, roi);
        let mut text = vis.read_text(&crop, 0.45, "default");
        if text.chars().count() > 130 {
            return String::new();
        }

        let mut has_ban_pan =
            !text.is_empty() && contains_any_keyword(&text, &self.profile.ban_pan_keywords, 86.0);
        let mut has_pct = LOADING_PCT_RE.is_match(&text);

        if !(has_ban_pan || has_pct) {
            let bright = vis.read_text(&crop, 0.45, "bright_text");
            if !bright.is_empty() && bright.chars().count() <= 130 {
                text = format!("{} {}", text, bright).trim().to_string();
                has_ban_pan = contains_any_keyword(&text, &self.profile.ban_pan_keywords, 86.0);
                has_pct = LOADING_PCT_RE.is_match(&text);
            }
        }
        if text.chars().count() > 130 {
            return String::new();
        }

        let has_generic =
            !text.is_empty() && contains_any_keyword(&text, &self.profile.loading_keywords, 88.0);
        if !(has_ban_pan || has_pct || has_generic) {
            return String::new();
        }

        if self.map_name.is_empty() {
            if let Some(m) = fuzzy_match_dict(&text, &self.profile.maps, 84.0) {
                self.map_name = m;
            }
        }

        if has_ban_pan {
            return "LOADING_MATCH".into();
        }
        if matches!(self.scene.as_str(), "UNKNOWN" | "LAUNCHING") {
            return "LAUNCHING".into();
        }
        if matches!(
            self.scene.as_str(),
            "IN_MATCH" | "MATCH_RESULTS" | "RETURNING_LOBBY"
        ) {
            return "RETURNING_LOBBY".into();
        }
        "LOADING_MATCH".into()
    }

    fn read_lobby_details(&mut self, frame: &BgrImage, vis: &mut VisionEngine) {
        let Some(roi) = self.get_roi("lobby_mode_card") else {
            return;
        };
        let mut crop = crop_roi(frame, roi);
        if !crop.is_empty() && crop.height < 180 {
            let scale = (220.0 / crop.height.max(1) as f32).max(2.0);
            crop = resize_bgr_bilinear(
                &crop,
                (crop.width as f32 * scale) as u32,
                (crop.height as f32 * scale) as u32,
            );
        }

        let lines = vis.read_lines(&crop, 0.45, "default");
        let mut mode_text = lines
            .iter()
            .map(|(t, _)| t.as_str())
            .collect::<Vec<_>>()
            .join(" ");
        let mut raw_lines: Vec<String> = lines.into_iter().map(|(t, _)| t).collect();

        if mode_text.is_empty() || !self.has_complete_lobby_fields(&mode_text) {
            let bright = vis.read_lines(&crop, 0.45, "bright_text");
            if !bright.is_empty() {
                let bt = bright
                    .iter()
                    .map(|(t, _)| t.as_str())
                    .collect::<Vec<_>>()
                    .join(" ");
                mode_text = if mode_text.is_empty() {
                    bt
                } else {
                    format!("{} | {}", mode_text, bt)
                };
                raw_lines.extend(bright.into_iter().map(|(t, _)| t));
            }
        }

        if !mode_text.is_empty() {
            let preserve = !self.map_name.is_empty();
            self.parse_mode_text(&mode_text, &raw_lines, preserve);
        }
    }

    fn has_complete_lobby_fields(&self, text: &str) -> bool {
        let up = text.to_uppercase();
        let has_persp = self
            .profile
            .perspective_modes
            .iter()
            .any(|p| up.contains(p));
        let has_digit = TEAM_DIGIT_RE.is_match(&up);
        let has_ranked = detect_ranked_label(text).is_some();
        let has_map = fuzzy_match_dict(text, &self.profile.maps, 76.0).is_some();
        has_persp && has_digit && has_ranked && has_map
    }

    fn read_match_watermark(
        &mut self,
        frame: &BgrImage,
        vis: &mut VisionEngine,
        prefetched: Option<Vec<(String, f32)>>,
    ) {
        let lines = prefetched.unwrap_or_else(|| self.ocr_watermark_lines(frame, vis));
        if lines.is_empty() {
            return;
        }
        let joined = lines
            .iter()
            .map(|(t, _)| t.as_str())
            .collect::<Vec<_>>()
            .join(" ");
        if contains_any_keyword(&joined, &kw_vec(LOBBY_WATERMARK_NOISE), 80.0) {
            return;
        }

        let mut best_line = joined.clone();
        let mut matched_map = None;
        for (txt, _) in &lines {
            if let Some(m) = fuzzy_match_dict(txt, &self.profile.maps, 84.0) {
                matched_map = Some(m);
                best_line = txt.clone();
                break;
            }
        }
        if matched_map.is_none() {
            matched_map = fuzzy_match_dict(&joined, &self.profile.maps, 84.0);
        }
        if let Some(ref m) = matched_map {
            self.map_name = m.clone();
        }
        if self.ranked_label.is_empty() {
            if let Some(r) = detect_ranked_label(&joined) {
                self.ranked_label = r.to_string();
            }
        }

        if let Some(ev) = self
            .match_themed_event(&best_line, 80.0)
            .or_else(|| self.match_themed_event(&joined, 80.0))
        {
            self.event_name = ev;
            self.is_themed_event = true;
            self.non_event_wm_streak = 0;
            self.watermark_settled = !self.map_name.is_empty();
            return;
        }

        if matched_map.is_some() {
            if contains_any_keyword(&best_line, &self.profile.event_keywords, 80.0) {
                self.is_themed_event = true;
                self.non_event_wm_streak = 0;
                self.watermark_settled = true;
            } else {
                self.non_event_wm_streak += 1;
                if self.non_event_wm_streak >= 2 {
                    self.event_name.clear();
                    self.is_themed_event = false;
                    self.watermark_settled = true;
                }
            }
        }
    }

    fn match_themed_event(&self, text: &str, cutoff: f32) -> Option<String> {
        if text.is_empty() || self.profile.themed_events.is_empty() {
            return None;
        }
        if let Some(hit) = fuzzy_match_dict(text, &self.profile.themed_events, cutoff) {
            return Some(hit);
        }

        let collapsed: String = strip_accents(text)
            .chars()
            .filter(|c| c.is_ascii_alphanumeric())
            .collect();
        if collapsed.len() < 6 {
            return None;
        }

        let mut best: Option<String> = None;
        let mut best_sc = 0.0f32;
        let min_cut = cutoff.max(82.0);
        for (canon, aliases) in &self.profile.themed_events {
            let iter = std::iter::once(canon.as_str()).chain(aliases.iter().map(|s| s.as_str()));
            for al in iter {
                let cal: String = strip_accents(al)
                    .chars()
                    .filter(|c| c.is_ascii_alphanumeric())
                    .collect();
                if cal.len() < 7 || collapsed.len() < (cal.len() * 7 / 10) {
                    continue;
                }
                let sc = partial_ratio(&cal, &collapsed);
                if sc >= min_cut && sc > best_sc {
                    best_sc = sc;
                    best = Some(canon.clone());
                }
            }
        }
        best
    }

    fn read_match_teammates(&mut self, frame: &BgrImage, vis: &mut VisionEngine) {
        if self.team_mode == "Solo" || self.max_team_size == 1 {
            self.team_count = Some(1);
            return;
        }
        let Some(roi) = self.get_roi("match_teammates") else {
            return;
        };
        let mut crop = crop_roi(frame, roi);
        if crop.is_empty() {
            return;
        }
        if crop.width < 360 {
            let scale = (360.0 / crop.width.max(1) as f32).max(2.0);
            crop = resize_bgr_bilinear(
                &crop,
                (crop.width as f32 * scale).round() as u32,
                (crop.height as f32 * scale).round() as u32,
            );
        }

        let boxed = vis.read_boxes(&crop, 0.50, "bright_text");
        if let Some(cand) = self.count_teammate_rows_from_boxes(&boxed, roi) {
            self.update_team_count_stable(cand);
        }
    }

    fn is_teammate_noise(&self, txt: &str, score: f32, fx1: f32) -> bool {
        let cleaned = txt.trim();
        if cleaned.is_empty() || cleaned.contains('/') || cleaned.chars().all(|c| c.is_ascii_digit())
        {
            return true;
        }
        if DISTANCE_MARKER_RE.is_match(cleaned) {
            return true;
        }
        let alnum: String = cleaned.chars().filter(|c| c.is_alphanumeric()).collect();
        let alnum_len = alnum.chars().count();
        if alnum_len < 2 || alnum.chars().all(|c| c.is_ascii_digit()) {
            return true;
        }
        if alnum_len == 2 && (score < 0.68 || fx1 > 0.060) {
            return true;
        }
        contains_any_keyword(cleaned, &kw_vec(TEAMMATE_CONTROL_NOISE), 82.0)
    }

    fn count_teammate_rows_from_boxes(&self, boxed: &[OcrBox], roi: [f32; 4]) -> Option<u32> {
        let [rx1, ry1, rx2, ry2] = roi;
        let rw = (rx2 - rx1).max(1e-6);
        let rh = (ry2 - ry1).max(1e-6);

        let mut valid: Vec<(f32, String)> = Vec::new();
        for b in boxed {
            let fx1 = rx1 + b.bbox[0] * rw;
            let fy1 = ry1 + b.bbox[1] * rh;
            let fy2 = ry1 + b.bbox[3] * rh;
            let fh = fy2 - fy1;
            if !(0.010..=0.049).contains(&fh) || fx1 > 0.095 {
                continue;
            }
            if self.is_teammate_noise(&b.text, b.score, fx1) {
                continue;
            }
            valid.push(((fy1 + fy2) * 0.5, b.text.trim().to_string()));
        }
        if valid.is_empty() {
            return None;
        }

        valid.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal));
        let mut rows: Vec<(f32, Vec<String>)> = Vec::new();
        for (cy, txt) in valid {
            if let Some((last_cy, last_txts)) = rows.last_mut() {
                if (cy - *last_cy).abs() <= 0.026 {
                    let n = last_txts.len() as f32;
                    *last_cy = (*last_cy * n + cy) / (n + 1.0);
                    last_txts.push(txt);
                    continue;
                }
            }
            rows.push((cy, vec![txt]));
        }

        let clean_ys: Vec<f32> = rows
            .into_iter()
            .filter(|(_, txts)| {
                !contains_any_keyword(&txts.join(" "), &kw_vec(TEAMMATE_CONTROL_NOISE), 82.0)
            })
            .map(|(cy, _)| cy)
            .collect();
        if clean_ys.is_empty() {
            return None;
        }

        let mut stacks: Vec<Vec<f32>> = Vec::new();
        for cy in clean_ys {
            if let Some(last_stack) = stacks.last_mut() {
                if let Some(&prev_y) = last_stack.last() {
                    if cy - prev_y <= 0.115 {
                        last_stack.push(cy);
                        continue;
                    }
                }
            }
            stacks.push(vec![cy]);
        }

        let best = stacks.into_iter().max_by(|a, b| {
            let mean_a = a.iter().sum::<f32>() / a.len() as f32;
            let mean_b = b.iter().sum::<f32>() / b.len() as f32;
            a.len().cmp(&b.len()).then_with(|| {
                (mean_b - 0.34)
                    .abs()
                    .partial_cmp(&(mean_a - 0.34).abs())
                    .unwrap_or(std::cmp::Ordering::Equal)
            })
        })?;

        Some((best.len() as u32).clamp(1, self.max_team_size))
    }

    fn update_team_count_stable(&mut self, candidate: u32) {
        let cand = candidate.clamp(1, self.max_team_size);
        self.team_count_samples.push(cand);
        if self.team_count_samples.len() > 20 {
            self.team_count_samples.remove(0);
        }

        match self.team_count {
            None => {
                self.team_count = Some(cand);
                self.pending_team_count = None;
                self.pending_team_count_streak = 0;
            }
            Some(cur) if cand == cur => {
                self.pending_team_count = None;
                self.pending_team_count_streak = 0;
                let hits = self.team_count_samples.iter().filter(|&&v| v == cur).count();
                if hits >= 6 {
                    self.team_count_locked = true;
                }
            }
            Some(cur) => {
                if self.pending_team_count == Some(cand) {
                    self.pending_team_count_streak += 1;
                } else {
                    self.pending_team_count = Some(cand);
                    self.pending_team_count_streak = 1;
                }
                let required = if self.team_count_locked {
                    6
                } else if cand > cur {
                    2
                } else {
                    4
                };
                if self.pending_team_count_streak >= required {
                    self.team_count = Some(cand);
                    self.pending_team_count = None;
                    self.pending_team_count_streak = 0;
                    self.team_count_locked = false;
                }
            }
        }

        if let Some(c) = self.team_count {
            if c >= 3 && self.team_mode.is_empty() {
                self.max_team_size = 4;
                self.team_mode = "Squad".into();
            }
        }
    }

    fn parse_mode_text(&mut self, text: &str, raw_lines: &[String], preserve_existing: bool) {
        let in_lobby_like = matches!(self.scene.as_str(), "LOBBY" | "MATCHMAKING");

        if let Some(mp) = fuzzy_match_dict(text, &self.profile.play_modes, 76.0) {
            if in_lobby_like || !preserve_existing || self.play_mode.is_empty() {
                self.play_mode = mp;
            }
        }

        let prev_map = self.map_name.clone();
        let mut map_changed = false;
        if let Some(mm) = fuzzy_match_dict(text, &self.profile.maps, 76.0) {
            if in_lobby_like
                || !preserve_existing
                || self.map_name.is_empty()
                || !matches!(
                    self.scene.as_str(),
                    "LOADING" | "LOADING_MATCH" | "RETURNING_LOBBY"
                )
            {
                map_changed = !prev_map.is_empty() && mm != prev_map;
                self.map_name = mm.clone();
                if self.play_mode == "Training" && mm != "Training Grounds" {
                    self.play_mode = "Classic".into();
                }
            }
        }

        let matched_ev = self.match_themed_event(text, 80.0);
        let found_ev = matched_ev.is_some()
            || contains_any_keyword(text, &self.profile.event_keywords, 80.0);
        if let Some(ev) = matched_ev {
            self.event_name = ev;
            self.is_themed_event = true;
        } else if found_ev {
            self.is_themed_event = true;
            if map_changed {
                self.event_name.clear();
            }
        } else if map_changed || !preserve_existing {
            self.is_themed_event = false;
            self.event_name.clear();
        }

        if let Some(rk) = detect_ranked_label(text) {
            self.ranked_label = rk.to_string();
        } else if map_changed || !preserve_existing {
            self.ranked_label.clear();
        }

        let cleaned_team = AUTO_MATCH_NOISE_RE.replace_all(text, " ").to_string();
        let upper = text.to_uppercase();
        for p_mode in &self.profile.perspective_modes {
            if upper.contains(p_mode) {
                self.perspective = p_mode.clone();
                break;
            }
        }

        if let Some(sz) = self.extract_team_size_from_lobby(text, raw_lines) {
            let mode_name = match sz {
                1 => "Solo",
                2 => "Duo",
                _ => "Squad",
            }
            .to_string();
            if in_lobby_like {
                self.apply_lobby_team_mode(&mode_name, sz);
            } else {
                self.max_team_size = sz;
                self.team_mode = mode_name;
            }
        } else {
            let alias_map: HashMap<String, Vec<String>> = self
                .profile
                .team_modes
                .iter()
                .map(|(k, v)| (k.clone(), v.aliases.clone()))
                .collect();
            if let Some(tm) = fuzzy_match_dict(&cleaned_team, &alias_map, 82.0) {
                let sz = self
                    .profile
                    .team_modes
                    .get(&tm)
                    .map(|d| d.max_size.max(1))
                    .unwrap_or(4);
                if in_lobby_like {
                    self.apply_lobby_team_mode(&tm, sz);
                } else {
                    self.team_mode = tm;
                    self.max_team_size = sz;
                }
            }
        }

        if in_lobby_like {
            if let Some(caps) = SQUAD_COUNT_RE.captures(&cleaned_team) {
                if let (Ok(c), Ok(m)) = (caps[1].parse::<u32>(), caps[2].parse::<u32>()) {
                    if matches!(m, 2 | 4) && c <= m {
                        self.max_team_size = m;
                        self.team_count = Some(c);
                    }
                }
            }
        }
    }

    fn apply_lobby_team_mode(&mut self, mode_name: &str, max_size: u32) {
        if self.team_mode.is_empty() || self.allow_instant_team_switch || mode_name == self.team_mode
        {
            self.team_mode = mode_name.to_string();
            self.max_team_size = max_size;
            self.pending_team_mode.clear();
            self.allow_instant_team_switch = false;
            return;
        }
        if self.pending_team_mode == mode_name {
            self.team_mode = mode_name.to_string();
            self.max_team_size = max_size;
            self.pending_team_mode.clear();
        } else {
            self.pending_team_mode = mode_name.to_string();
        }
    }

    fn extract_team_size_from_lobby(&self, text: &str, raw_lines: &[String]) -> Option<u32> {
        for (idx, line) in raw_lines.iter().enumerate() {
            let up = line.to_uppercase();
            if ["TPP", "FPP", "TP", "FP"].iter().any(|p| up.contains(p)) {
                let mut probe = up.clone();
                if let Some(nxt) = raw_lines.get(idx + 1) {
                    let t = nxt.trim();
                    if !t.is_empty() && t.len() <= 2 && t.chars().all(|c| c.is_ascii_digit()) {
                        probe = format!("{} {}", up, t);
                    }
                }
                if let Some(caps) = TEAM_DIGIT_RE.captures(&probe) {
                    if let Ok(n) = caps[1].parse::<u32>() {
                        return Some(n);
                    }
                }
            }
        }

        if let Some(caps) = TEAM_DIGIT_RE.captures(&text.to_uppercase()) {
            if let Ok(n) = caps[1].parse::<u32>() {
                return Some(n);
            }
        }
        None
    }

    pub fn format_state(&self, device_tag: &str) -> String {
        let base_scene = translate_pubg_scene(&self.scene, &self.language);
        if base_scene.is_empty() {
            return translate_playing_state(&self.language, device_tag);
        }
        if matches!(
            self.scene.as_str(),
            "LAUNCHING" | "MODE_SELECT" | "RETURNING_LOBBY"
        ) {
            return base_scene.to_string();
        }

        let scene_label = if self.scene == "MATCH_RESULTS" && !self.result_placement.is_empty() {
            format!("{} ({})", base_scene, self.result_placement)
        } else {
            base_scene.to_string()
        };

        let display_play = if !self.play_mode.is_empty() {
            translate_pubg_play_mode(&self.play_mode, &self.language)
        } else {
            String::new()
        };
        let display_map = if !self.map_name.is_empty() {
            translate_pubg_map(&self.map_name, &self.language)
        } else {
            String::new()
        };
        let display_event = if !self.event_name.is_empty() {
            translate_pubg_event(&self.event_name, &self.language)
        } else {
            String::new()
        };
        let event_fb = translate_pubg_event_fallback(&self.language);
        let display_ranked = if !self.ranked_label.is_empty() {
            translate_pubg_ranked(&self.ranked_label, &self.language)
        } else {
            String::new()
        };

        let mut mode_parts: Vec<String> = Vec::new();
        if !display_play.is_empty()
            && !display_map
                .to_lowercase()
                .contains(&display_play.to_lowercase())
        {
            mode_parts.push(display_play);
        }
        if !display_map.is_empty() {
            let mp = if !display_event.is_empty()
                && !display_map
                    .to_lowercase()
                    .contains(&display_event.to_lowercase())
            {
                format!("{} ({})", display_map, display_event)
            } else if self.is_themed_event {
                format!("{} ({})", display_map, event_fb)
            } else {
                display_map
            };
            mode_parts.push(mp);
        } else if !display_event.is_empty() {
            mode_parts.push(display_event);
        }
        if !display_ranked.is_empty() {
            mode_parts.push(display_ranked);
        }

        let mut tail: Vec<String> = Vec::new();
        if self.team_mode == "Solo" {
            tail.push("Solo".into());
        } else if let Some(tc) = self.team_count {
            let lbl = if self.team_mode.is_empty() {
                translate_pubg_team_fallback(&self.language)
            } else {
                &self.team_mode
            };
            tail.push(format!("{} {}/{}", lbl, tc, self.max_team_size));
        } else if !self.team_mode.is_empty() {
            tail.push(self.team_mode.clone());
        }
        if !self.perspective.is_empty() {
            tail.push(self.perspective.clone());
        }

        let mut all = vec![scene_label];
        if !mode_parts.is_empty() {
            all.push(mode_parts.join(" - "));
        }
        all.extend(tail);
        all.join(" • ")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_pubg_lobby_mode_parser_en_and_vi() {
        let mut det = PubgMobileDetector::new("en");
        det.scene = "LOBBY".into();
        let raw = vec![
            "Tát Láp Dy Doi | TPP4".to_string(),
            "C Din - Xp Hang | Erangel".to_string(),
        ];
        det.parse_mode_text(&raw.join(" "), &raw, false);
        assert_eq!(det.team_mode, "Squad");
        assert_eq!(det.max_team_size, 4);
        assert_eq!(
            det.format_state(""),
            "In Lobby • Classic - Erangel - Ranked • Squad • TPP"
        );

        det.language = "vi".into();
        assert_eq!(
            det.format_state(""),
            "Ở sảnh • Cổ Điển - Erangel - Xếp Hạng • Squad • TPP"
        );
    }
}
