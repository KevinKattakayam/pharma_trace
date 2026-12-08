"""Bounded image usability and conservative printed-label observations.

No image-quality result or OCR field establishes package authenticity.
"""
from __future__ import annotations

import base64
import hashlib
import io
import re
from datetime import datetime, timezone

from PIL import Image, ImageFilter, ImageStat, UnidentifiedImageError
from pydantic import BaseModel, Field

from services.evidence_engine import Observation, SourceClass

EXTRACTION_VERSION = "printed-label-v1"
QUALITY_VERSION = "pillow-quality-v1"
MAX_PIXELS = 16_000_000
MAX_TEXT = 4000


class QualityFinding(BaseModel):
    code: str
    explanation: str
    action: str


class ImageQuality(BaseModel):
    version: str = QUALITY_VERSION
    state: str
    width: int | None = None
    height: int | None = None
    artifact_hash: str
    findings: list[QualityFinding] = Field(default_factory=list)


def _bytes(image: str) -> bytes:
    payload = image.split(",", 1)[-1] if image.startswith("data:") else image
    return base64.b64decode(payload, validate=True)


def assess_image(image: str) -> ImageQuality:
    raw = _bytes(image)
    digest = hashlib.sha256(raw).hexdigest()
    try:
        with Image.open(io.BytesIO(raw)) as source:
            if source.format not in {"JPEG", "PNG", "WEBP"} or source.width * source.height > MAX_PIXELS:
                raise ValueError("unsupported format or excessive pixel count")
            width, height = source.size
            # Thumbnail bounds all subsequent pixel work, even for large accepted images.
            gray = source.convert("L")
            gray.thumbnail((640, 640))
            contrast = ImageStat.Stat(gray).stddev[0]
            edge = ImageStat.Stat(gray.filter(ImageFilter.FIND_EDGES)).stddev[0]
            bright = ImageStat.Stat(gray).mean[0]
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return ImageQuality(state="insufficient_visual_evidence", artifact_hash=digest,
                            findings=[QualityFinding(code="unreadable_image", explanation="The image could not be decoded safely.",
                                                     action="Retake the relevant package panel as JPEG, PNG or WebP.")])
    findings: list[QualityFinding] = []
    if min(width, height) < 320:
        findings.append(QualityFinding(code="low_resolution", explanation="Small text may be unreadable at this resolution.",
                                       action="Move closer to the printed field and keep the full field in view."))
    if contrast < 25:
        findings.append(QualityFinding(code="low_contrast", explanation="Printed text has little contrast.",
                                       action="Use even lighting and avoid reflections."))
    if contrast < 15 and (bright < 45 or bright > 220):
        findings.append(QualityFinding(code="exposure", explanation="The image is too dark or too bright for reliable text reading.",
                                       action="Adjust the lighting and retake the relevant region."))
    if edge < 12:
        findings.append(QualityFinding(code="possible_blur", explanation="Fine edges are weak; focus or motion may affect text.",
                                       action="Hold the camera steady and focus on the printed field."))
    return ImageQuality(state="requires_improvement" if findings else "adequate_for_inspection",
                        width=width, height=height, artifact_hash=digest, findings=findings)


_FIELDS = {
    "brand_name": re.compile(r"\bbrand\s*[:#-]\s*([^\n]{2,80})", re.I),
    "ingredient": re.compile(r"\b(?:contains|composition|active ingredient)\s*[:#-]\s*([^\n]{2,120})", re.I),
    "batch": re.compile(r"\b(?:batch|lot)\s*(?:no\.?|number|#|:)?\s*[:#-]?\s*([A-Z0-9][A-Z0-9/-]{2,30})\b", re.I),
    "expiry": re.compile(r"\b(?:exp(?:iry)?|use\s*by)\s*(?:date|:)?\s*[:#-]?\s*(\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}(?:-\d{2})?)\b", re.I),
    "manufactured": re.compile(r"\b(?:mfg|manufactured)\s*(?:date|on)?\s*[:#-]\s*(\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}(?:-\d{2})?)\b", re.I),
    "strength": re.compile(r"\b(\d+(?:\.\d+)?\s*(?:mcg|µg|mg|g|ml)(?:\s*/\s*(?:ml|tablet|capsule))?)\b", re.I),
    "dosage_form": re.compile(r"\b(?:dosage\s*form|form)\s*[:#-]\s*(tablet|capsule|injection|syrup|suspension|cream)\b", re.I),
    "release_form": re.compile(r"\b(?:release|formulation)\s*[:#-]\s*(immediate|extended|modified|sustained)(?:[- ]release)?\b", re.I),
    "manufacturer": re.compile(r"\b(?:mfg\.?\s*by|manufactured\s*by|manufacturer)\s*[:#-]?\s*([^\n]{3,100})", re.I),
    "pack_quantity": re.compile(r"\bpack(?:age)?\s*(?:size|quantity)\s*[:#-]\s*(\d{1,4}\s*(?:tablets|capsules|ml|vials))\b", re.I),
    "identifier": re.compile(r"\b(?:GTIN|NDC)\s*[:#-]\s*([0-9][0-9-]{7,20})\b", re.I),
}


def extract_printed_fields(run_id: str, text: str | None, *, image_hash: str,
                           start: int = 0, quality: str = "unreviewed") -> list[Observation]:
    """Parse client-provided text; its OCR engine and region are unverified."""
    if not text:
        return []
    if len(text) > MAX_TEXT:
        raise ValueError("OCR text exceeds limit")
    observations: list[Observation] = []
    now = datetime.now(timezone.utc).isoformat()
    for claim, pattern in _FIELDS.items():
        for match in list(pattern.finditer(text))[:4]:
            value = match.group(1).strip()
            observations.append(Observation(
                evidence_id=f"{run_id}:{start + len(observations)}", run_id=run_id,
                subject="medicine_package", claim_type=claim, original_value=match.group(0),
                normalized_value=value, source_class=SourceClass.user,
                source_id="client_supplied_text", acquired_at=now,
                extraction_method="pattern_on_client_text", extraction_version=EXTRACTION_VERSION,
                artifact_hash=image_hash, quality=quality, review_status="unreviewed"))
            if len(observations) >= 32:
                return observations
    return observations
