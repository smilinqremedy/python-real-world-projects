"""
Image validation, preprocessing, caption generation (with optional BLIP/ViT-GPT2
pretrained model and grounded Pillow visual-descriptor fallback), and SQLite history.
"""
from __future__ import annotations

import csv
import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageFilter, ImageStat, UnidentifiedImageError

ALLOWED_FORMATS = {"JPEG", "PNG"}
MIN_DIM = 32
MAX_DIM = 8192

CAPTION_DISCLAIMER = (
    "Notice: Automated captions describe observable visual patterns or model predictions "
    "and may omit objects, misinterpret scenes, or require human editing. Never treat "
    "unverified captions as complete descriptions of safety-critical scenes."
)


class ImageValidationError(ValueError):
    """Raised when an uploaded image fails format, integrity, or dimension checks."""


@dataclass
class ValidatedImageInfo:
    file_path: str
    image_format: str
    width: int
    height: int
    mode: str
    aspect_label: str


@dataclass
class CaptionResult:
    image_path: str
    image_format: str
    width: int
    height: int
    generated_caption: str
    confidence_note: str
    model_name: str
    disclaimer: str = CAPTION_DISCLAIMER


class ImageCaptionService:
    """Validates JPEG/PNG images, preprocesses pixels, and generates grounded captions."""

    def __init__(self, db_path: str = "caption_history.db", enable_hf: Optional[bool] = None):
        self.db_path = db_path
        self.enable_hf = (
            os.getenv("ENABLE_HF_CAPTIONING", "0") == "1" if enable_hf is None else enable_hf
        )
        self._hf_pipeline = None
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS caption_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    image_format TEXT NOT NULL,
                    width INTEGER NOT NULL,
                    height INTEGER NOT NULL,
                    generated_caption TEXT NOT NULL,
                    edited_caption TEXT NOT NULL,
                    model_name TEXT NOT NULL
                )
                """
            )

    def validate_and_preprocess(self, image_path: str, target_size: Tuple[int, int] = (224, 224)) -> Tuple[ValidatedImageInfo, Image.Image]:
        """
        Validate that `image_path` is a readable JPEG or PNG within safe dimensions,
        then return metadata and a preprocessed RGB image.
        """
        if not os.path.exists(image_path):
            raise ImageValidationError(f"Image file not found: {image_path}")

        try:
            with Image.open(image_path) as probe:
                img_format = (probe.format or "").upper()
                probe.verify()
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise ImageValidationError(f"Corrupted or unreadable image file: {exc}") from exc

        if img_format not in ALLOWED_FORMATS:
            raise ImageValidationError(
                f"Unsupported image format '{img_format}'. Only JPEG and PNG are supported."
            )

        with Image.open(image_path) as img:
            width, height = img.size
            orig_mode = img.mode
            if width < MIN_DIM or height < MIN_DIM:
                raise ImageValidationError(
                    f"Image dimensions ({width}x{height}) are below minimum {MIN_DIM}x{MIN_DIM}px."
                )
            if width > MAX_DIM or height > MAX_DIM:
                raise ImageValidationError(
                    f"Image dimensions ({width}x{height}) exceed maximum {MAX_DIM}x{MAX_DIM}px."
                )

            rgb = img.convert("RGB")
            preprocessed = rgb.resize(target_size, Image.Resampling.BILINEAR)

        if width > height * 1.15:
            aspect_label = "landscape"
        elif height > width * 1.15:
            aspect_label = "portrait"
        else:
            aspect_label = "square"

        info = ValidatedImageInfo(
            file_path=image_path,
            image_format=img_format,
            width=width,
            height=height,
            mode=orig_mode,
            aspect_label=aspect_label,
        )
        return info, preprocessed

    def _try_hf_caption(self, image: Image.Image) -> Optional[Tuple[str, str]]:
        if not self.enable_hf:
            return None
        try:
            from transformers import pipeline  # type: ignore

            if self._hf_pipeline is None:
                self._hf_pipeline = pipeline("image-to-text", model="Salesforce/blip-image-captioning-base")
            out = self._hf_pipeline(image, max_new_tokens=40)
            return out[0]["generated_text"].strip(), "Salesforce/blip-image-captioning-base"
        except Exception:
            return None

    def _grounded_visual_summary(self, info: ValidatedImageInfo, rgb_224: Image.Image) -> Tuple[str, str]:
        """
        Describe strictly observable visual properties (orientation, tone, dominant color hue,
        contrast, and edge complexity) without inventing unverified scene objects.
        """
        stat = ImageStat.Stat(rgb_224)
        r_mean, g_mean, b_mean = stat.mean
        luminance = 0.299 * r_mean + 0.587 * g_mean + 0.114 * b_mean
        contrast = sum(stat.stddev) / 3.0

        edges = rgb_224.convert("L").filter(ImageFilter.FIND_EDGES)
        edge_mean = ImageStat.Stat(edges).mean[0]

        brightness_desc = "bright" if luminance > 170 else ("dark" if luminance < 75 else "moderately lit")
        contrast_desc = "high-contrast" if contrast > 55 else ("low-contrast" if contrast < 22 else "balanced-contrast")
        detail_desc = "richly textured or detailed" if edge_mean > 28 else ("smooth or minimalist" if edge_mean < 10 else "moderately detailed")

        max_c = max(r_mean, g_mean, b_mean)
        min_c = min(r_mean, g_mean, b_mean)
        if max_c - min_c < 14:
            tone = "neutral/grayscale-leaning"
        elif r_mean >= g_mean and r_mean >= b_mean:
            tone = "warm red/orange-tinted" if g_mean > b_mean + 15 else "red-dominant"
        elif g_mean >= r_mean and g_mean >= b_mean:
            tone = "green-dominant"
        else:
            tone = "cool blue-dominant"

        caption = (
            f"A {brightness_desc}, {contrast_desc} {info.aspect_label} {info.image_format} image "
            f"({info.width}x{info.height} px) with {tone} tones and a {detail_desc} composition."
        )
        confidence_note = (
            "Visual-statistic baseline (no object-level semantic claim invented; "
            "enable BLIP transformer model for object/scene captions)."
        )
        return caption, confidence_note

    def generate_caption(self, image_path: str) -> CaptionResult:
        info, preprocessed = self.validate_and_preprocess(image_path)
        hf_res = self._try_hf_caption(preprocessed)
        if hf_res is not None:
            caption, model_name = hf_res
            conf_note = "Pretrained Vision-Language Decoder (BLIP); review for accuracy."
        else:
            caption, conf_note = self._grounded_visual_summary(info, preprocessed)
            model_name = "grounded-pillow-visual-encoder-v1"

        return CaptionResult(
            image_path=image_path,
            image_format=info.image_format,
            width=info.width,
            height=info.height,
            generated_caption=caption,
            confidence_note=conf_note,
            model_name=model_name,
        )

    def save_caption(self, result: CaptionResult, edited_caption: Optional[str] = None) -> int:
        final_caption = (edited_caption if edited_caption is not None else result.generated_caption).strip()
        if not final_caption:
            raise ValueError("Caption cannot be empty when saving.")
        created_at = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO caption_history
                (created_at, filename, image_format, width, height, generated_caption, edited_caption, model_name)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    created_at,
                    os.path.basename(result.image_path),
                    result.image_format,
                    result.width,
                    result.height,
                    result.generated_caption,
                    final_caption,
                    result.model_name,
                ),
            )
            return int(cur.lastrowid)

    def update_caption(self, record_id: int, edited_caption: str) -> None:
        cleaned = edited_caption.strip()
        if not cleaned:
            raise ValueError("Edited caption cannot be empty.")
        with self._connect() as conn:
            conn.execute(
                "UPDATE caption_history SET edited_caption = ? WHERE id = ?",
                (cleaned, record_id),
            )

    def list_history(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM caption_history ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def export_history(self, output_path: str, fmt: Optional[str] = None) -> str:
        items = self.list_history(limit=1000)
        parent = os.path.dirname(output_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        resolved = (fmt or os.path.splitext(output_path)[1].lstrip(".") or "json").lower()
        if resolved == "csv":
            with open(output_path, "w", encoding="utf-8", newline="") as handle:
                fieldnames = [
                    "id", "created_at", "filename", "image_format", "width", "height",
                    "generated_caption", "edited_caption", "model_name",
                ]
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(items)
        elif resolved == "txt":
            with open(output_path, "w", encoding="utf-8") as handle:
                for item in items:
                    handle.write(f"[{item['filename']} ({item['width']}x{item['height']})] {item['edited_caption']}\n")
        else:
            with open(output_path, "w", encoding="utf-8") as handle:
                json.dump({"captions": items, "disclaimer": CAPTION_DISCLAIMER}, handle, indent=2)
        return output_path
