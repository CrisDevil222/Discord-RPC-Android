use crate::adb::BgrImage;
use crate::i18n::strip_accents;
use crate::version::APP_ID;
use flate2::read::GzDecoder;
use once_cell::sync::OnceCell;
use ort::environment::Environment;
use ort::session::Session;
use ort::value::Tensor;
use regex::Regex;
use std::collections::{HashMap, VecDeque};
use std::env;
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};

const EMBEDDED_ORT_DLL_GZ: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/onnxruntime.dll.gz"));
const EMBEDDED_DET_ONNX_GZ: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/det_model.onnx.gz"));
const EMBEDDED_REC_ONNX_GZ: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/rec_model.onnx.gz"));
const EMBEDDED_LATIN_DICT: &str = include_str!("../embedded/latin_dict.txt");
static ORT_ENV: OnceCell<Environment> = OnceCell::new();

#[derive(Debug, Clone)]
pub struct OcrBox {
    pub text: String,
    pub score: f32,
    pub bbox: [f32; 4], // Normalized [nx1, ny1, nx2, ny2]
}

pub fn resize_bgr_bilinear(src: &BgrImage, dst_w: u32, dst_h: u32) -> BgrImage {
    if src.is_empty() || dst_w == 0 || dst_h == 0 {
        return BgrImage {
            width: 0,
            height: 0,
            data: Vec::new(),
        };
    }
    if src.width == dst_w && src.height == dst_h {
        return src.clone();
    }

    let sw = src.width as usize;
    let sh = src.height as usize;
    let dw = dst_w as usize;
    let dh = dst_h as usize;
    let mut out = vec![0u8; dw * dh * 3];

    let x_ratio = sw as f32 / dw as f32;
    let y_ratio = sh as f32 / dh as f32;

    for dy in 0..dh {
        let fy = ((dy as f32 + 0.5) * y_ratio - 0.5).clamp(0.0, (sh - 1) as f32);
        let y0 = fy.floor() as usize;
        let y1 = (y0 + 1).min(sh - 1);
        let wy = fy - y0 as f32;

        for dx in 0..dw {
            let fx = ((dx as f32 + 0.5) * x_ratio - 0.5).clamp(0.0, (sw - 1) as f32);
            let x0 = fx.floor() as usize;
            let x1 = (x0 + 1).min(sw - 1);
            let wx = fx - x0 as f32;

            let i00 = (y0 * sw + x0) * 3;
            let i10 = (y0 * sw + x1) * 3;
            let i01 = (y1 * sw + x0) * 3;
            let i11 = (y1 * sw + x1) * 3;
            let dst_idx = (dy * dw + dx) * 3;

            for c in 0..3 {
                let top = src.data[i00 + c] as f32 * (1.0 - wx) + src.data[i10 + c] as f32 * wx;
                let bot = src.data[i01 + c] as f32 * (1.0 - wx) + src.data[i11 + c] as f32 * wx;
                out[dst_idx + c] = (top * (1.0 - wy) + bot * wy).round().clamp(0.0, 255.0) as u8;
            }
        }
    }

    BgrImage {
        width: dst_w,
        height: dst_h,
        data: out,
    }
}

pub fn normalize_frame_for_vision(frame: &BgrImage, max_width: u32) -> BgrImage {
    if frame.is_empty() || max_width == 0 || frame.width <= max_width {
        return frame.clone();
    }
    let ratio = max_width as f32 / frame.width as f32;
    let new_h = ((frame.height as f32 * ratio).round() as u32).max(1);
    resize_bgr_bilinear(frame, max_width, new_h)
}

pub fn compute_frame_signature(frame: &BgrImage) -> Option<Vec<u8>> {
    if frame.is_empty() {
        return None;
    }
    let small = resize_bgr_bilinear(frame, 64, 36);
    let mut gray = Vec::with_capacity(64 * 36);
    for px in small.data.chunks_exact(3) {
        let g = ((px[0] as u32 * 29 + px[1] as u32 * 150 + px[2] as u32 * 77) >> 8) as u8;
        gray.push(g);
    }
    Some(gray)
}

pub fn frames_changed(prev: Option<&[u8]>, curr: Option<&[u8]>) -> bool {
    let (Some(p), Some(c)) = (prev, curr) else {
        return true;
    };
    if p.len() != c.len() || p.is_empty() {
        return true;
    }
    let mut diffs: Vec<u8> = p
        .iter()
        .zip(c.iter())
        .map(|(&a, &b)| a.abs_diff(b))
        .collect();
    let mean = diffs.iter().map(|&d| d as f32).sum::<f32>() / diffs.len() as f32;
    if mean >= 0.8 {
        return true;
    }
    diffs.sort_unstable();
    let p98_idx = ((diffs.len() as f32 * 0.98) as usize).min(diffs.len() - 1);
    (diffs[p98_idx] as f32) >= 6.0
}

pub fn crop_roi(frame: &BgrImage, roi: [f32; 4]) -> BgrImage {
    if frame.is_empty() {
        return BgrImage {
            width: 0,
            height: 0,
            data: Vec::new(),
        };
    }
    let w = frame.width as usize;
    let h = frame.height as usize;
    let x1 = ((roi[0] * w as f32) as usize).min(w.saturating_sub(1));
    let y1 = ((roi[1] * h as f32) as usize).min(h.saturating_sub(1));
    let x2 = ((roi[2] * w as f32) as usize).clamp(x1 + 1, w);
    let y2 = ((roi[3] * h as f32) as usize).clamp(y1 + 1, h);

    let cw = x2 - x1;
    let ch = y2 - y1;
    let mut out = Vec::with_capacity(cw * ch * 3);
    for y in y1..y2 {
        let start = (y * w + x1) * 3;
        out.extend_from_slice(&frame.data[start..start + cw * 3]);
    }
    BgrImage {
        width: cw as u32,
        height: ch as u32,
        data: out,
    }
}

pub fn preprocess_for_ocr(crop: &BgrImage, mode: &str) -> BgrImage {
    if crop.is_empty() {
        return crop.clone();
    }
    let mut work = if crop.height < 96 {
        let scale = (96.0 / crop.height.max(1) as f32).max(2.0);
        resize_bgr_bilinear(
            crop,
            ((crop.width as f32 * scale).round() as u32).max(1),
            ((crop.height as f32 * scale).round() as u32).max(1),
        )
    } else {
        crop.clone()
    };

    if mode == "bright_text" {
        // Contrast-stretched grayscale enhancement matching CLAHE bright HUD text boost
        let mut lumas = Vec::with_capacity((work.width * work.height) as usize);
        for px in work.data.chunks_exact(3) {
            let l = ((px[0] as u32 * 29 + px[1] as u32 * 150 + px[2] as u32 * 77) >> 8) as u8;
            lumas.push(l);
        }
        let mut sorted = lumas.clone();
        sorted.sort_unstable();
        let lo = sorted[sorted.len() * 5 / 100] as f32;
        let hi = (sorted[sorted.len() * 98 / 100] as f32).max(lo + 16.0);
        let scale = 255.0 / (hi - lo);

        for (idx, &l) in lumas.iter().enumerate() {
            let v = ((l as f32 - lo) * scale).round().clamp(0.0, 255.0) as u8;
            let o = idx * 3;
            work.data[o] = v;
            work.data[o + 1] = v;
            work.data[o + 2] = v;
        }
    }

    work
}

pub fn partial_ratio(needle: &str, haystack: &str) -> f32 {
    let n: Vec<char> = needle.chars().collect();
    let h: Vec<char> = haystack.chars().collect();
    if n.is_empty() || h.is_empty() {
        return 0.0;
    }
    if n.len() > h.len() {
        return partial_ratio(haystack, needle);
    }

    let m = n.len();
    let mut best = 0.0f32;
    for start in 0..=(h.len() - m) {
        let win = &h[start..start + m];
        let dist = levenshtein_chars(&n, win);
        let score = (1.0 - (dist as f32 / m as f32)) * 100.0;
        if score > best {
            best = score;
            if best >= 99.9 {
                return 100.0;
            }
        }
    }
    best
}

fn levenshtein_chars(a: &[char], b: &[char]) -> usize {
    let mut prev: Vec<usize> = (0..=b.len()).collect();
    let mut curr = vec![0usize; b.len() + 1];
    for (i, &ca) in a.iter().enumerate() {
        curr[0] = i + 1;
        for (j, &cb) in b.iter().enumerate() {
            let cost = usize::from(ca != cb);
            curr[j + 1] = (prev[j + 1] + 1).min(curr[j] + 1).min(prev[j] + cost);
        }
        std::mem::swap(&mut prev, &mut curr);
    }
    prev[b.len()]
}

fn contains_word_boundary(haystack_ascii: &str, word_ascii: &str) -> bool {
    let pat = format!(r"\b{}\b", regex::escape(word_ascii));
    Regex::new(&pat)
        .map(|re| re.is_match(haystack_ascii))
        .unwrap_or(false)
}

pub fn fuzzy_match_dict(
    text: &str,
    mapping: &HashMap<String, Vec<String>>,
    score_cutoff: f32,
) -> Option<String> {
    let normalized = text
        .to_lowercase()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    if normalized.is_empty() {
        return None;
    }
    let ascii_norm = strip_accents(text);

    let mut best_label: Option<String> = None;
    let mut best_score = 0.0f32;

    for (canonical, aliases) in mapping {
        let iter = std::iter::once(canonical.as_str()).chain(aliases.iter().map(|s| s.as_str()));
        for alias in iter {
            let alias_low = alias.trim().to_lowercase();
            let alias_ascii = strip_accents(alias);
            if alias_low.is_empty() {
                continue;
            }
            let score = if alias_ascii.len() <= 3 {
                if !alias_ascii.is_empty() && contains_word_boundary(&ascii_norm, &alias_ascii) {
                    100.0 + alias_low.len() as f32 * 0.01
                } else {
                    continue;
                }
            } else if normalized.contains(&alias_low)
                || (!alias_ascii.is_empty() && ascii_norm.contains(&alias_ascii))
            {
                100.0 + alias_low.len() as f32 * 0.01
            } else if alias_ascii.len() <= 6
                || ascii_norm.len() < ((alias_ascii.len() as f32 * 0.65) as usize).max(4)
            {
                continue;
            } else {
                let s1 = partial_ratio(&alias_low, &normalized);
                let s2 = if !alias_ascii.is_empty() {
                    partial_ratio(&alias_ascii, &ascii_norm)
                } else {
                    0.0
                };
                s1.max(s2)
            };

            if score >= score_cutoff && score > best_score {
                best_score = score;
                best_label = Some(canonical.clone());
            }
        }
    }
    best_label
}

pub fn contains_any_keyword(text: &str, keywords: &[String], score_cutoff: f32) -> bool {
    let normalized = text
        .to_lowercase()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    if normalized.is_empty() {
        return false;
    }
    let ascii_norm = strip_accents(text);

    for kw in keywords {
        let kw_low = kw.trim().to_lowercase();
        let kw_ascii = strip_accents(kw);
        if kw_low.is_empty() {
            continue;
        }
        if kw_ascii.len() <= 3 {
            if !kw_ascii.is_empty() && contains_word_boundary(&ascii_norm, &kw_ascii) {
                return true;
            }
            continue;
        }
        if normalized.contains(&kw_low)
            || (!kw_ascii.is_empty() && ascii_norm.contains(&kw_ascii))
        {
            return true;
        }
        if kw_ascii.len() > 6
            && ascii_norm.len() >= ((kw_ascii.len() as f32 * 0.65) as usize).max(4)
        {
            if partial_ratio(&kw_low, &normalized).max(partial_ratio(&kw_ascii, &ascii_norm))
                >= score_cutoff
            {
                return true;
            }
        }
    }
    false
}

fn ensure_unpacked_runtime_file(dir: &Path, filename: &str, gz_bytes: &[u8]) -> Result<PathBuf, String> {
    let target = dir.join(filename);
    if target.is_file() && fs::metadata(&target).map(|m| m.len() > 10_000).unwrap_or(false) {
        return Ok(target);
    }
    let mut decoder = GzDecoder::new(gz_bytes);
    let mut raw = Vec::new();
    decoder
        .read_to_end(&mut raw)
        .map_err(|e| format!("Failed to decompress {}: {}", filename, e))?;
    let tmp = dir.join(format!("{}.tmp.{}", filename, std::process::id()));
    fs::write(&tmp, &raw).map_err(|e| format!("Failed to write {}: {}", filename, e))?;
    let _ = fs::rename(&tmp, &target);
    if !target.is_file() {
        fs::write(&target, &raw).map_err(|e| e.to_string())?;
    }
    Ok(target)
}

pub struct VisionEngine {
    ocr_threads: usize,
    det_session: Option<Session>,
    rec_session: Option<Session>,
    vocab: Vec<String>,
    init_failed: bool,
}

impl VisionEngine {
    pub fn new(ocr_threads: usize) -> Self {
        let mut vocab = Vec::with_capacity(505);
        vocab.push(String::new()); // 0 = CTC blank
        for line in EMBEDDED_LATIN_DICT.lines() {
            vocab.push(line.trim_end_matches('\r').to_string());
        }
        vocab.push(" ".to_string()); // trailing space token

        Self {
            ocr_threads: ocr_threads.clamp(1, 4),
            det_session: None,
            rec_session: None,
            vocab,
            init_failed: false,
        }
    }

    fn ensure_initialized(&mut self) -> bool {
        if self.det_session.is_some() && self.rec_session.is_some() {
            return true;
        }
        if self.init_failed {
            return false;
        }

        let runtime_dir = env::var("LOCALAPPDATA")
            .map(PathBuf::from)
            .unwrap_or_else(|_| env::temp_dir())
            .join(APP_ID)
            .join("runtime_v3");
        if fs::create_dir_all(&runtime_dir).is_err() {
            self.init_failed = true;
            return false;
        }

        let Ok(ort_dll) =
            ensure_unpacked_runtime_file(&runtime_dir, "onnxruntime.dll", EMBEDDED_ORT_DLL_GZ)
        else {
            self.init_failed = true;
            return false;
        };
        let Ok(det_path) = ensure_unpacked_runtime_file(
            &runtime_dir,
            "PP-OCRv6_det_tiny.onnx",
            EMBEDDED_DET_ONNX_GZ,
        ) else {
            self.init_failed = true;
            return false;
        };
        let Ok(rec_path) = ensure_unpacked_runtime_file(
            &runtime_dir,
            "latin_PP-OCRv5_rec_mobile.onnx",
            EMBEDDED_REC_ONNX_GZ,
        ) else {
            self.init_failed = true;
            return false;
        };

        let ort_env = match ORT_ENV.get_or_try_init(|| -> Result<Environment, String> {
            env::set_var("ORT_DYLIB_PATH", &ort_dll);
            let builder = ort::init_from(&ort_dll).map_err(|e| e.to_string())?;
            builder.build().map_err(|e| e.to_string())
        }) {
            Ok(e) => e,
            Err(_) => {
                self.init_failed = true;
                return false;
            }
        };

        let threads = self.ocr_threads;
        let build_sess = |model_path: &Path| -> Result<Session, ort::Error> {
            Session::builder(ort_env)?
                .with_intra_threads(threads)?
                .with_inter_threads(1)?
                .with_intra_op_spinning(false)?
                .with_inter_op_spinning(false)?
                .with_memory_pattern(false)?
                .commit_from_file(model_path)
        };

        match (build_sess(&det_path), build_sess(&rec_path)) {
            (Ok(det), Ok(rec)) => {
                self.det_session = Some(det);
                self.rec_session = Some(rec);
                true
            }
            _ => {
                self.init_failed = true;
                false
            }
        }
    }

    pub fn read_boxes(&mut self, crop: &BgrImage, min_score: f32, mode: &str) -> Vec<OcrBox> {
        if crop.is_empty() || !self.ensure_initialized() {
            return Vec::new();
        }

        let prepared = preprocess_for_ocr(crop, mode);
        if prepared.is_empty() {
            return Vec::new();
        }

        let mut boxes = self.detect_text_regions(&prepared);
        if boxes.is_empty() && prepared.height <= 220 {
            // Single-line tight crop fallback
            boxes.push([0, 0, prepared.width, prepared.height]);
        }

        let pw = prepared.width as f32;
        let ph = prepared.height as f32;
        let mut out = Vec::new();

        for [x1, y1, x2, y2] in boxes {
            if x2 <= x1 + 2 || y2 <= y1 + 2 {
                continue;
            }
            let sub = crop_pixel_rect(&prepared, x1, y1, x2, y2);
            if let Some((txt, sc)) = self.recognize_line(&sub) {
                let cleaned = txt.trim().to_string();
                if !cleaned.is_empty() && sc >= min_score {
                    out.push(OcrBox {
                        text: cleaned,
                        score: sc,
                        bbox: [
                            (x1 as f32 / pw).clamp(0.0, 1.0),
                            (y1 as f32 / ph).clamp(0.0, 1.0),
                            (x2 as f32 / pw).clamp(0.0, 1.0),
                            (y2 as f32 / ph).clamp(0.0, 1.0),
                        ],
                    });
                }
            }
        }
        out
    }

    pub fn read_lines(&mut self, crop: &BgrImage, min_score: f32, mode: &str) -> Vec<(String, f32)> {
        self.read_boxes(crop, min_score, mode)
            .into_iter()
            .map(|b| (b.text, b.score))
            .collect()
    }

    pub fn read_text(&mut self, crop: &BgrImage, min_score: f32, mode: &str) -> String {
        self.read_lines(crop, min_score, mode)
            .into_iter()
            .map(|(t, _)| t)
            .collect::<Vec<_>>()
            .join(" ")
    }

    fn detect_text_regions(&mut self, img: &BgrImage) -> Vec<[u32; 4]> {
        let Some(det) = self.det_session.as_mut() else {
            return Vec::new();
        };

        let (h, w) = (img.height as f32, img.width as f32);
        let limit_side = 736.0f32;
        let ratio = if h.max(w) > limit_side {
            limit_side / h.max(w)
        } else {
            1.0
        };
        let rw = (((w * ratio / 32.0).round() as u32) * 32).max(32);
        let rh = (((h * ratio / 32.0).round() as u32) * 32).max(32);
        let resized = resize_bgr_bilinear(img, rw, rh);

        let hw = (rw * rh) as usize;
        let mut chw = vec![0.0f32; 3 * hw];
        for idx in 0..hw {
            let p = idx * 3;
            chw[idx] = resized.data[p] as f32 / 127.5 - 1.0;
            chw[hw + idx] = resized.data[p + 1] as f32 / 127.5 - 1.0;
            chw[2 * hw + idx] = resized.data[p + 2] as f32 / 127.5 - 1.0;
        }

        let Ok(input_tensor) = Tensor::from_array(([1usize, 3, rh as usize, rw as usize], chw)) else {
            return Vec::new();
        };
        let Ok(outputs) = det.run(ort::inputs![input_tensor]) else {
            return Vec::new();
        };
        let Ok((_, prob_slice)) = outputs[0].try_extract_tensor::<f32>() else {
            return Vec::new();
        };
        if prob_slice.len() < hw {
            return Vec::new();
        }

        extract_db_boxes(prob_slice, rw as usize, rh as usize, img.width, img.height)
    }

    fn recognize_line(&mut self, line_img: &BgrImage) -> Option<(String, f32)> {
        let rec = self.rec_session.as_mut()?;
        if line_img.is_empty() {
            return None;
        }

        let target_h = 48u32;
        let ratio = line_img.width as f32 / line_img.height.max(1) as f32;
        let resized_w = ((target_h as f32 * ratio).ceil() as u32).clamp(8, 1600);
        let pad_w = resized_w.max(320);

        let resized = resize_bgr_bilinear(line_img, resized_w, target_h);
        let plane = (target_h * pad_w) as usize;
        let mut chw = vec![0.0f32; 3 * plane];

        for y in 0..target_h as usize {
            for x in 0..resized_w as usize {
                let src_i = (y * resized_w as usize + x) * 3;
                let dst_i = y * pad_w as usize + x;
                chw[dst_i] = resized.data[src_i] as f32 / 127.5 - 1.0;
                chw[plane + dst_i] = resized.data[src_i + 1] as f32 / 127.5 - 1.0;
                chw[2 * plane + dst_i] = resized.data[src_i + 2] as f32 / 127.5 - 1.0;
            }
        }

        let input_tensor =
            Tensor::from_array(([1usize, 3, target_h as usize, pad_w as usize], chw)).ok()?;
        let outputs = rec.run(ort::inputs![input_tensor]).ok()?;
        let (shape, probs) = outputs[0].try_extract_tensor::<f32>().ok()?;
        if shape.len() != 3 {
            return None;
        }
        let steps = shape[1] as usize;
        let classes = shape[2] as usize;
        if steps == 0 || classes == 0 {
            return None;
        }

        let mut text = String::new();
        let mut score_sum = 0.0f32;
        let mut count = 0usize;
        let mut prev_idx = usize::MAX;

        for t in 0..steps {
            let row = &probs[t * classes..(t + 1) * classes];
            let mut best_idx = 0usize;
            let mut best_p = f32::NEG_INFINITY;
            for (i, &p) in row.iter().enumerate() {
                if p > best_p {
                    best_p = p;
                    best_idx = i;
                }
            }
            if best_idx != 0 && best_idx != prev_idx {
                if let Some(ch_str) = self.vocab.get(best_idx) {
                    text.push_str(ch_str);
                    score_sum += best_p;
                    count += 1;
                }
            }
            prev_idx = best_idx;
        }

        if count == 0 {
            return None;
        }
        Some((text, score_sum / count as f32))
    }
}

fn crop_pixel_rect(img: &BgrImage, x1: u32, y1: u32, x2: u32, y2: u32) -> BgrImage {
    let w = img.width as usize;
    let x1 = (x1 as usize).min(w.saturating_sub(1));
    let y1 = (y1 as usize).min(img.height.saturating_sub(1) as usize);
    let x2 = (x2 as usize).clamp(x1 + 1, w);
    let y2 = (y2 as usize).clamp(y1 + 1, img.height as usize);
    let cw = x2 - x1;
    let ch = y2 - y1;
    let mut data = Vec::with_capacity(cw * ch * 3);
    for y in y1..y2 {
        let s = (y * w + x1) * 3;
        data.extend_from_slice(&img.data[s..s + cw * 3]);
    }
    BgrImage {
        width: cw as u32,
        height: ch as u32,
        data,
    }
}

fn extract_db_boxes(
    prob: &[f32],
    mw: usize,
    mh: usize,
    orig_w: u32,
    orig_h: u32,
) -> Vec<[u32; 4]> {
    let thresh = 0.30f32;
    let box_thresh = 0.35f32;
    let unclip_ratio = 1.6f32;

    let mut mask = vec![0u8; mw * mh];
    for y in 0..mh {
        for x in 0..mw {
            if prob[y * mw + x] > thresh {
                mask[y * mw + x] = 1;
            }
        }
    }

    // 2x2 dilation matching DBPostProcess(use_dilation=True)
    let mut dilated = mask.clone();
    for y in 0..mh.saturating_sub(1) {
        for x in 0..mw.saturating_sub(1) {
            if mask[y * mw + x] == 1 {
                dilated[y * mw + x + 1] = 1;
                dilated[(y + 1) * mw + x] = 1;
                dilated[(y + 1) * mw + x + 1] = 1;
            }
        }
    }

    let mut visited = vec![false; mw * mh];
    let mut queue = VecDeque::new();
    let mut rects: Vec<[u32; 4]> = Vec::new();
    let sx = orig_w as f32 / mw as f32;
    let sy = orig_h as f32 / mh as f32;

    for sy_i in 0..mh {
        for sx_i in 0..mw {
            let root = sy_i * mw + sx_i;
            if dilated[root] == 0 || visited[root] {
                continue;
            }
            visited[root] = true;
            queue.push_back((sx_i, sy_i));

            let (mut min_x, mut max_x) = (sx_i, sx_i);
            let (mut min_y, mut max_y) = (sy_i, sy_i);
            let mut score_sum = 0.0f32;
            let mut area_px = 0usize;

            while let Some((cx, cy)) = queue.pop_front() {
                min_x = min_x.min(cx);
                max_x = max_x.max(cx);
                min_y = min_y.min(cy);
                max_y = max_y.max(cy);
                score_sum += prob[cy * mw + cx];
                area_px += 1;

                let neighbors = [
                    (cx.wrapping_sub(1), cy),
                    (cx + 1, cy),
                    (cx, cy.wrapping_sub(1)),
                    (cx, cy + 1),
                ];
                for (nx, ny) in neighbors {
                    if nx < mw && ny < mh {
                        let ni = ny * mw + nx;
                        if dilated[ni] == 1 && !visited[ni] {
                            visited[ni] = true;
                            queue.push_back((nx, ny));
                        }
                    }
                }
            }

            let bw = (max_x - min_x + 1) as f32;
            let bh = (max_y - min_y + 1) as f32;
            if bw < 3.0 || bh < 3.0 || area_px < 6 {
                continue;
            }
            let mean_score = score_sum / area_px as f32;
            if mean_score < box_thresh {
                continue;
            }

            let dist = (bw * bh * unclip_ratio) / (2.0 * (bw + bh));
            let ux1 = ((min_x as f32 - dist).max(0.0) * sx).floor() as u32;
            let uy1 = ((min_y as f32 - dist).max(0.0) * sy).floor() as u32;
            let ux2 = (((max_x + 1) as f32 + dist).min(mw as f32) * sx).ceil() as u32;
            let uy2 = (((max_y + 1) as f32 + dist).min(mh as f32) * sy).ceil() as u32;

            let fx1 = ux1.min(orig_w.saturating_sub(2));
            let fy1 = uy1.min(orig_h.saturating_sub(2));
            let fx2 = ux2.clamp(fx1 + 2, orig_w);
            let fy2 = uy2.clamp(fy1 + 2, orig_h);
            rects.push([fx1, fy1, fx2, fy2]);
        }
    }

    // Sort top-to-bottom (grouping rows within 10px), then left-to-right
    rects.sort_by_key(|r| r[1]);
    let mut line_grouped: Vec<(u32, [u32; 4])> = Vec::with_capacity(rects.len());
    let mut cur_line = 0u32;
    let mut prev_y = 0u32;
    for (i, r) in rects.into_iter().enumerate() {
        if i > 0 && r[1].saturating_sub(prev_y) >= 10 {
            cur_line += 1;
        }
        prev_y = r[1];
        line_grouped.push((cur_line, r));
    }
    line_grouped.sort_by_key(|(line_id, r)| (*line_id, r[0]));
    line_grouped.into_iter().map(|(_, r)| r).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_fuzzy_matching_and_accents() {
        let mut maps = HashMap::new();
        maps.insert("Erangel".into(), vec!["erangel".into()]);
        maps.insert("Rondo".into(), vec!["rondo".into()]);
        assert_eq!(
            fuzzy_match_dict("Erangél - Chế độ Chủ đề", &maps, 80.0).as_deref(),
            Some("Erangel")
        );

        let mut team = HashMap::new();
        team.insert("Duo".into(), vec!["duo".into(), "đôi".into()]);
        assert!(fuzzy_match_dict("Tät Lap Bay Dor TPP 44 Rondo", &team, 80.0).is_none());
    }

    #[test]
    fn test_live_onnx_ocr_pipeline() {
        // Render crisp 5x7 block letters "ERANGEL" onto a white 280x96 BGR canvas
        let glyphs: &[(&str, [u8; 7])] = &[
            ("E", [0b11111, 0b10000, 0b10000, 0b11110, 0b10000, 0b10000, 0b11111]),
            ("R", [0b11110, 0b10001, 0b10001, 0b11110, 0b10100, 0b10010, 0b10001]),
            ("A", [0b01110, 0b10001, 0b10001, 0b11111, 0b10001, 0b10001, 0b10001]),
            ("N", [0b10001, 0b11001, 0b10101, 0b10011, 0b10001, 0b10001, 0b10001]),
            ("G", [0b01111, 0b10000, 0b10000, 0b10111, 0b10001, 0b10001, 0b01111]),
            ("E", [0b11111, 0b10000, 0b10000, 0b11110, 0b10000, 0b10000, 0b11111]),
            ("L", [0b10000, 0b10000, 0b10000, 0b10000, 0b10000, 0b10000, 0b11111]),
        ];
        let w = 280usize;
        let h = 96usize;
        let mut data = vec![245u8; w * h * 3];
        let scale = 4usize;
        let mut cursor_x = 30usize;
        let start_y = 30usize;
        for (_, rows) in glyphs {
            for (gy, &bits) in rows.iter().enumerate() {
                for gx in 0..5usize {
                    if (bits >> (4 - gx)) & 1 == 1 {
                        for dy in 0..scale {
                            for dx in 0..scale {
                                let px = cursor_x + gx * scale + dx;
                                let py = start_y + gy * scale + dy;
                                if px < w && py < h {
                                    let idx = (py * w + px) * 3;
                                    data[idx] = 15;
                                    data[idx + 1] = 15;
                                    data[idx + 2] = 15;
                                }
                            }
                        }
                    }
                }
            }
            cursor_x += 7 * scale;
        }
        let img = BgrImage {
            width: w as u32,
            height: h as u32,
            data,
        };
        let mut engine = VisionEngine::new(2);
        let text = engine.read_text(&img, 0.25, "default");
        assert!(
            !text.is_empty(),
            "Expected ONNX OCR engine to initialize and recognize synthetic text"
        );
        let mut maps = HashMap::new();
        maps.insert("Erangel".into(), vec!["erangel".into()]);
        assert_eq!(
            fuzzy_match_dict(&text, &maps, 65.0).as_deref(),
            Some("Erangel"),
            "Recognized text '{}' should fuzzy-match Erangel",
            text
        );
    }
}
