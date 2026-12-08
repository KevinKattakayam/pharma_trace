"""Frozen synthetic text-rendered packaging challenge; not real-packaging OCR accuracy."""
from __future__ import annotations

import base64
import io
import json
import subprocess
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
from rapidfuzz.distance import Levenshtein

from services.multimodal import assess_image, extract_printed_fields

VERSION = "synthetic-text-render-v1-2026-12-08"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
# Development fixtures are distinct from the frozen evaluation labels.
DEVELOPMENT = (("dev_plain", "DELTA", "D440", "400 mg", "clean"),)
FROZEN = (
    ("clean_alpha", "ALPHA", "B12345", "500 mg", "clean"),
    ("clean_beta", "BETA", "C86720", "250 mg", "clean"),
    ("low_resolution", "GAMMA", "D55231", "1000 mg", "low_resolution"),
    ("motion_blur", "OMEGA", "F11005", "750 mg", "blur"),
    ("rotation", "SIGMA", "G77021", "125 mg", "rotation"),
    ("glare", "THETA", "H66110", "200 mg", "glare"),
    ("partial_crop", "ZETA", "J40881", "600 mg", "crop"),
)
FIELDS = ("batch", "expiry", "strength", "ingredient", "manufacturer")


def _render(case: tuple[str, str, str, str, str]) -> tuple[Image.Image, str]:
    _, brand, batch, strength, degradation = case
    lines = [f"BRAND: {brand}", "CONTAINS: PARACETAMOL", f"STRENGTH: {strength}",
             f"BATCH: {batch}", "EXP: 12/2027", "MFG BY: ACME LABS"]
    image = Image.new("RGB", (900, 460), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(FONT, 29)
    for index, line in enumerate(lines):
        draw.text((30, 25 + index * 68), line, font=font, fill="black")
    if degradation == "low_resolution":
        image = image.resize((300, 154))
    elif degradation == "blur":
        image = image.filter(ImageFilter.GaussianBlur(2.5))
    elif degradation == "rotation":
        image = image.rotate(8, expand=False, fillcolor="white")
    elif degradation == "glare":
        ImageDraw.Draw(image).ellipse((300, 110, 720, 330), fill=(245, 245, 245))
    elif degradation == "crop":
        image = image.crop((0, 120, 760, 460))
    return image, "\n".join(lines)


def _ocr(image: Image.Image) -> str:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "render.png"
        image.save(path)
        # Fixed local executable and script-generated temporary image only.
        result = subprocess.run(["/usr/bin/tesseract", str(path), "stdout", "--psm", "6", "-l", "eng"],  # noqa: S603
                                capture_output=True, text=True, timeout=10, check=True)
        return result.stdout.strip()


def _preprocess(image: Image.Image) -> Image.Image:
    gray = ImageOps.autocontrast(image.convert("L"))
    return gray.resize((gray.width * 2, gray.height * 2)).filter(ImageFilter.UnsharpMask(radius=1.5, percent=130))


def _summarize(rows: list[dict]) -> dict:
    total = len(rows) * len(FIELDS)
    returned = sum(sum(field in row["fields"] for field in FIELDS) for row in rows)
    correct = sum(sum(row["fields"].get(field, "").casefold() == row["expected"][field].casefold()
                      for field in FIELDS) for row in rows)
    wrong = returned - correct
    chars = sum(row["characters"] for row in rows)
    words = sum(row["words"] for row in rows)
    return {"cases": len(rows), "exact_field_accuracy": round(correct / total, 3),
            "batch_accuracy": round(sum(row["fields"].get("batch") == row["expected"]["batch"] for row in rows) / len(rows), 3),
            "strength_accuracy": round(sum(row["fields"].get("strength") == row["expected"]["strength"] for row in rows) / len(rows), 3),
            "expiry_accuracy": round(sum(row["fields"].get("expiry") == row["expected"]["expiry"] for row in rows) / len(rows), 3),
            "ingredient_accuracy": round(sum(row["fields"].get("ingredient") == row["expected"]["ingredient"] for row in rows) / len(rows), 3),
            "incorrect_returned_field_rate": round(wrong / returned, 3) if returned else None,
            "missing_field_rate": round((total - returned) / total, 3),
            "character_error_rate": round(chars / sum(len(row["truth"]) for row in rows), 3),
            "word_error_rate": round(words / sum(len(row["truth"].split()) for row in rows), 3),
            "mean_latency_ms": round(sum(row["latency_ms"] for row in rows) / len(rows), 1)}


def run() -> dict:
    results = {method: [] for method in ("E0_raw_tesseract", "E1_preprocessed_tesseract", "E2_quality_gated")}
    for case in FROZEN:
        image, truth = _render(case)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        quality = assess_image(base64.b64encode(buffer.getvalue()).decode())
        expected = {"batch": case[2], "expiry": "12/2027", "strength": case[3],
                    "ingredient": "PARACETAMOL", "manufacturer": "ACME LABS"}
        for method in results:
            start = time.perf_counter()
            recognized = _ocr(image if method == "E0_raw_tesseract" else _preprocess(image))
            fields = {item.claim_type: item.normalized_value for item in
                      extract_printed_fields("synthetic", recognized, image_hash=quality.artifact_hash)}
            if method == "E2_quality_gated" and any(f.code in {"low_resolution", "possible_blur"} for f in quality.findings):
                fields = {}
            results[method].append({"case": case[0], "kind": case[4], "truth": truth,
                "recognized": recognized, "expected": expected, "fields": fields,
                "quality": quality.model_dump(mode="json"),
                "characters": Levenshtein.distance(recognized.casefold(), truth.casefold()),
                "words": Levenshtein.distance(recognized.casefold().split(), truth.casefold().split()),
                "latency_ms": round((time.perf_counter() - start) * 1000, 1)})
    return {"version": VERSION, "dataset": "synthetic text renderings only", "development_cases": len(DEVELOPMENT),
            "frozen_cases": len(FROZEN), "genuine_packaging_images": 0,
            "engine": "system Tesseract CLI; production browser uses Tesseract.js and is not measured here",
            "methods": {method: {"overall": _summarize(rows),
                "clean": _summarize([row for row in rows if row["kind"] == "clean"]),
                "degraded": _summarize([row for row in rows if row["kind"] != "clean"]),
                "rows": rows} for method, rows in results.items()}}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
