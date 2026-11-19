"""Computer vision utilities: normalized ROI cropping, template matching, RapidOCR, and fuzzy matching."""

from __future__ import annotations

import logging
import os
import re
import unicodedata
from pathlib import Path
from typing import Iterable, Optional, Sequence

import cv2
import numpy as np
from rapidfuzz import fuzz

try:
    from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR
except ImportError:  # pragma: no cover
    LangRec = None
    ModelType = None
    OCRVersion = None
    RapidOCR = None


def strip_accents(text: str) -> str:
    """Normalize Vietnamese/Latin text to lowercase accent-stripped ASCII."""
    replaced = text.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", replaced)
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return " ".join(stripped.lower().split())


def is_landscape(frame: Optional[np.ndarray]) -> bool:
    """Return True if frame is a valid landscape image (width > height)."""
    if frame is None or frame.size == 0:
        return False
    h, w = frame.shape[:2]
    return w > h


def normalize_frame_for_vision(
    frame: Optional[np.ndarray],
    max_width: int = 1280,
) -> Optional[np.ndarray]:
    """Downscale ultra-high-resolution ADB frames cleanly so OCR runs 4-6x faster."""
    if frame is None or frame.size == 0:
        return frame
    h, w = frame.shape[:2]
    if w <= max_width or max_width <= 0:
        return frame
    new_h = max(1, int(round(h * (max_width / float(w)))))
    return cv2.resize(frame, (max_width, new_h), interpolation=cv2.INTER_AREA)


def compute_frame_signature(frame: Optional[np.ndarray]) -> Optional[np.ndarray]:
    """Compute a tiny 64x36 grayscale signature for millisecond screen-change detection."""
    if frame is None or frame.size == 0:
        return None
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    return cv2.resize(gray, (64, 36), interpolation=cv2.INTER_AREA)


def frames_changed(
    prev_sig: Optional[np.ndarray],
    curr_sig: Optional[np.ndarray],
    mean_thresh: float = 0.8,
    p98_thresh: float = 6.0,
) -> bool:
    """Return True when two 64x36 signatures differ meaningfully in overall or local UI."""
    if prev_sig is None or curr_sig is None or prev_sig.shape != curr_sig.shape:
        return True
    diff = np.abs(curr_sig.astype(np.int16) - prev_sig.astype(np.int16))
    if float(diff.mean()) >= mean_thresh:
        return True
    return float(np.percentile(diff, 98)) >= p98_thresh


def crop_roi(frame: np.ndarray, roi: Sequence[float]) -> np.ndarray:
    """Crop a normalized [x1, y1, x2, y2] region (0.0..1.0) from an image."""
    if frame is None or frame.size == 0 or len(roi) != 4:
        return np.empty((0, 0, 3), dtype=np.uint8)

    h, w = frame.shape[:2]
    x1 = max(0, min(w - 1, int(roi[0] * w)))
    y1 = max(0, min(h - 1, int(roi[1] * h)))
    x2 = max(x1 + 1, min(w, int(roi[2] * w)))
    y2 = max(y1 + 1, min(h, int(roi[3] * h)))
    return frame[y1:y2, x1:x2]


def preprocess_for_ocr(crop: np.ndarray, mode: str = "default") -> np.ndarray:
    """Enhance small or stylized HUD text crops before OCR."""
    if crop is None or crop.size == 0:
        return crop

    h, w = crop.shape[:2]
    if h < 96:
        scale = max(2.0, 96.0 / max(1, h))
        crop = cv2.resize(crop, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_CUBIC)

    if mode == "bright_text":
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
        enhanced = clahe.apply(gray)
        return cv2.cvtColor(enhanced, cv2.COLOR_GRAY2BGR)

    return crop


def fuzzy_match_dict(
    text: str,
    mapping: dict[str, list[str]],
    score_cutoff: float = 80.0,
) -> Optional[str]:
    """Match noisy OCR output against `{canonical_label: [aliases...]}` (accent-insensitive)."""
    normalized = " ".join(text.lower().split())
    ascii_norm = strip_accents(text)
    if not normalized:
        return None

    best_label: Optional[str] = None
    best_score = 0.0

    for canonical, aliases in mapping.items():
        candidates = [canonical, *aliases]
        for alias in candidates:
            alias_low = alias.lower().strip()
            alias_ascii = strip_accents(alias)
            if not alias_low:
                continue
            if len(alias_ascii) <= 3:
                if alias_ascii and re.search(rf"\b{re.escape(alias_ascii)}\b", ascii_norm):
                    score = 100.0 + len(alias_low) * 0.01
                else:
                    continue
            elif alias_low in normalized or (alias_ascii and alias_ascii in ascii_norm):
                score = 100.0 + len(alias_low) * 0.01
            elif len(alias_ascii) <= 6 or len(ascii_norm) < max(4, int(len(alias_ascii) * 0.65)):
                # Avoid short OCR snippets (e.g. "Tao") false-matching long aliases via partial_ratio
                continue
            else:
                raw_score = float(fuzz.partial_ratio(alias_low, normalized))
                ascii_score = float(fuzz.partial_ratio(alias_ascii, ascii_norm)) if alias_ascii else 0.0
                score = max(raw_score, ascii_score)
            if score >= score_cutoff and score > best_score:
                best_score = score
                best_label = canonical

    return best_label


def contains_any_keyword(
    text: str,
    keywords: Iterable[str],
    score_cutoff: float = 82.0,
) -> bool:
    """Return True if any keyword is present (exact or fuzzy, accent-insensitive) in OCR text."""
    normalized = " ".join(text.lower().split())
    ascii_norm = strip_accents(text)
    if not normalized:
        return False

    for kw in keywords:
        kw_low = kw.lower().strip()
        kw_ascii = strip_accents(kw)
        if not kw_low:
            continue
        if len(kw_ascii) <= 3:
            if kw_ascii and re.search(rf"\b{re.escape(kw_ascii)}\b", ascii_norm):
                return True
            continue
        if kw_low in normalized or (kw_ascii and kw_ascii in ascii_norm):
            return True
        if len(kw_ascii) > 6 and len(ascii_norm) >= max(4, int(len(kw_ascii) * 0.65)):
            if max(fuzz.partial_ratio(kw_low, normalized), fuzz.partial_ratio(kw_ascii, ascii_norm)) >= score_cutoff:
                return True
    return False


_ORT_SPIN_PATCHED = False


def _disable_ort_thread_spinning() -> None:
    """Prevent ONNX Runtime worker threads from busy-spinning CPU cores between ops."""
    global _ORT_SPIN_PATCHED
    if _ORT_SPIN_PATCHED:
        return
    try:
        from rapidocr.inference_engine.onnxruntime import main as ort_main

        orig_init = ort_main.OrtInferSession._init_sess_opts

        @staticmethod
        def _low_cpu_sess_opts(cfg):
            sess_opt = orig_init(cfg)
            try:
                sess_opt.add_session_config_entry("session.intra_op.allow_spinning", "0")
                sess_opt.add_session_config_entry("session.inter_op.allow_spinning", "0")
            except Exception:
                pass
            return sess_opt

        ort_main.OrtInferSession._init_sess_opts = _low_cpu_sess_opts
        _ORT_SPIN_PATCHED = True
    except Exception:
        pass


class VisionEngine:
    """Lazy-loading OCR and multi-scale OpenCV template matcher tuned for low CPU overhead."""

    def __init__(self, ocr_lang: str = "vi", ocr_threads: int = 2) -> None:
        self.ocr_lang = ocr_lang.lower().strip()
        self.ocr_threads = max(1, min(4, int(ocr_threads)))
        self._ocr: Optional[RapidOCR] = None
        self._template_cache: dict[Path, Optional[np.ndarray]] = {}
        try:
            cv2.setNumThreads(min(2, self.ocr_threads))
        except Exception:
            pass

    def _get_ocr(self) -> Optional[RapidOCR]:
        if self._ocr is None and RapidOCR is not None:
            logging.getLogger("RapidOCR").setLevel(logging.ERROR)
            _disable_ort_thread_spinning()
            threads = max(1, min(4, self.ocr_threads))
            base_ort = {
                "Global.use_cls": False,
                "Global.log_level": "error",
                "EngineConfig.onnxruntime.intra_op_num_threads": threads,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                "EngineConfig.onnxruntime.enable_cpu_mem_arena": False,
                "Det.limit_type": "max",
                "Det.limit_side_len": 736,
            }
            if self.ocr_lang in ("vi", "latin") and OCRVersion is not None and LangRec is not None and ModelType is not None:
                try:
                    self._ocr = RapidOCR(
                        params={
                            **base_ort,
                            "Det.ocr_version": OCRVersion.PPOCRV6,
                            "Det.model_type": ModelType.TINY,
                            "Rec.ocr_version": OCRVersion.PPOCRV5,
                            "Rec.lang_type": LangRec.LATIN,
                            "Rec.model_type": ModelType.MOBILE,
                        }
                    )
                except Exception:
                    try:
                        self._ocr = RapidOCR(
                            params={
                                **base_ort,
                                "Rec.ocr_version": OCRVersion.PPOCRV5,
                                "Rec.lang_type": LangRec.LATIN,
                                "Rec.model_type": ModelType.MOBILE,
                            }
                        )
                    except Exception:
                        self._ocr = RapidOCR()
            else:
                try:
                    self._ocr = RapidOCR(params=base_ort)
                except Exception:
                    self._ocr = RapidOCR()
            logging.getLogger("RapidOCR").setLevel(logging.ERROR)
        return self._ocr

    def read_boxes(
        self,
        crop: np.ndarray,
        min_score: float = 0.45,
        preprocess_mode: str = "default",
    ) -> list[tuple[str, float, tuple[float, float, float, float]]]:
        """Run OCR on an image crop and return `[(text, confidence, (nx1, ny1, nx2, ny2)), ...]`."""
        if crop is None or crop.size == 0:
            return []
        ocr = self._get_ocr()
        if ocr is None:
            return []

        prepared = preprocess_for_ocr(crop, mode=preprocess_mode)
        ph, pw = prepared.shape[:2]
        if ph <= 0 or pw <= 0:
            return []

        output = ocr(prepared, box_thresh=0.35)
        txts = getattr(output, "txts", None)
        scores = getattr(output, "scores", None)
        boxes = getattr(output, "boxes", None)
        if not txts:
            return []

        results: list[tuple[str, float, tuple[float, float, float, float]]] = []
        for idx, txt in enumerate(txts):
            score = float(scores[idx]) if scores is not None and idx < len(scores) else 1.0
            cleaned = str(txt).strip()
            if not cleaned or score < min_score:
                continue
            if boxes is not None and idx < len(boxes):
                poly = boxes[idx]
                xs = [float(pt[0]) / pw for pt in poly]
                ys = [float(pt[1]) / ph for pt in poly]
                bbox = (
                    max(0.0, min(1.0, min(xs))),
                    max(0.0, min(1.0, min(ys))),
                    max(0.0, min(1.0, max(xs))),
                    max(0.0, min(1.0, max(ys))),
                )
            else:
                bbox = (0.0, 0.0, 1.0, 1.0)
            results.append((cleaned, score, bbox))
        return results

    def read_lines(
        self,
        crop: np.ndarray,
        min_score: float = 0.45,
        preprocess_mode: str = "default",
    ) -> list[tuple[str, float]]:
        """Run OCR on an image crop and return `[(text, confidence), ...]`."""
        if crop is None or crop.size == 0:
            return []
        ocr = self._get_ocr()
        if ocr is None:
            return []

        prepared = preprocess_for_ocr(crop, mode=preprocess_mode)
        output = ocr(prepared, box_thresh=0.35)
        txts = getattr(output, "txts", None)
        scores = getattr(output, "scores", None)
        if not txts:
            return []

        results: list[tuple[str, float]] = []
        for idx, txt in enumerate(txts):
            score = float(scores[idx]) if scores is not None and idx < len(scores) else 1.0
            cleaned = str(txt).strip()
            if cleaned and score >= min_score:
                results.append((cleaned, score))
        return results

    def read_text(
        self,
        crop: np.ndarray,
        min_score: float = 0.45,
        preprocess_mode: str = "default",
    ) -> str:
        """Read all text lines from a crop joined by spaces."""
        lines = self.read_lines(crop, min_score=min_score, preprocess_mode=preprocess_mode)
        return " ".join(txt for txt, _ in lines)

    def _load_template(self, template_path: Path) -> Optional[np.ndarray]:
        if template_path not in self._template_cache:
            if template_path.is_file():
                self._template_cache[template_path] = cv2.imread(str(template_path), cv2.IMREAD_GRAYSCALE)
            else:
                self._template_cache[template_path] = None
        return self._template_cache[template_path]

    def match_template(
        self,
        crop: np.ndarray,
        template_path: Path,
        threshold: float = 0.78,
        scales: tuple[float, ...] = (0.85, 0.95, 1.0, 1.05, 1.15),
    ) -> float:
        """Match a template image against a crop across scales. Returns best score >= threshold, else 0.0."""
        tmpl = self._load_template(template_path)
        if tmpl is None or crop is None or crop.size == 0:
            return 0.0

        gray_crop = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
        ch, cw = gray_crop.shape[:2]
        th, tw = tmpl.shape[:2]

        best = 0.0
        for scale in scales:
            sw, sh = int(tw * scale), int(th * scale)
            if sw < 8 or sh < 8 or sw > cw or sh > ch:
                continue
            resized = tmpl if scale == 1.0 else cv2.resize(tmpl, (sw, sh), interpolation=cv2.INTER_AREA)
            res = cv2.matchTemplate(gray_crop, resized, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, _ = cv2.minMaxLoc(res)
            if max_val > best:
                best = float(max_val)

        return best if best >= threshold else 0.0

    def match_best_template_in_dir(
        self,
        crop: np.ndarray,
        directory: Path,
        threshold: float = 0.75,
    ) -> tuple[Optional[str], float]:
        """Find the highest-scoring template PNG inside a directory (stem used as label)."""
        if not directory.is_dir() or crop is None or crop.size == 0:
            return None, 0.0

        best_name: Optional[str] = None
        best_score = 0.0
        for file in sorted(directory.glob("*.png")):
            score = self.match_template(crop, file, threshold=threshold)
            if score > best_score:
                best_score = score
                best_name = file.stem.replace("_", " ")
        return best_name, best_score
