"""Separate synthetic text-rendering challenge for the installed Tesseract.js worker."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

VERSION = "synthetic-text-render-v2-2026-12-08"
FONT_SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_SERIF = "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"
DEVELOPMENT = (("dev_concentration", "RHO", "CIPROFLOXACIN", "5 mg/mL", "K81O0", "clean", FONT_SERIF),)
FROZEN = (
    ("serif_clean", "EPSILON", "IBUPROFEN", "200 mg", "A19O0", "clean", FONT_SERIF),
    ("sans_clean", "LAMBDA", "PARACETAMOL", "650 mg", "L3201", "clean", FONT_SANS),
    ("blur_light", "MU", "METFORMIN", "500 mg", "M5510", "blur_light", FONT_SANS),
    ("blur_heavy", "NU", "AMLODIPINE", "5 mg", "N87O1", "blur_heavy", FONT_SERIF),
    ("low_resolution", "XI", "CETIRIZINE", "10 mg", "X100O", "low_resolution", FONT_SANS),
    ("rotated", "OMICRON", "ATORVASTATIN", "20 mg", "O72O0", "rotation", FONT_SERIF),
    ("glare", "PI", "DOXYCYCLINE", "100 mg", "P50O1", "glare", FONT_SANS),
    ("cropped", "TAU", "AZITHROMYCIN", "250 mg", "T9810", "crop", FONT_SERIF),
    ("concentration", "UPSILON", "SALBUTAMOL", "5 mg/mL", "U110O", "clean", FONT_SANS),
    ("combination", "PHI", "AMOXICILLIN 500 mg + CLAVULANATE 125 mg", "500 mg", "F41O0", "clean", FONT_SERIF),
    ("weak_contrast", "CHI", "LOSARTAN", "50 mg", "C12O9", "weak_contrast", FONT_SANS),
    ("different_expiry", "PSI", "OMEPRAZOLE", "40 mg", "S44O8", "rotation", FONT_SANS),
)


def render(case: tuple) -> tuple[Image.Image, str, dict]:
    _, brand, ingredient, strength, batch, degradation, font_path = case
    expiry = "09/2028" if case[0] == "different_expiry" else "12/2027"
    lines = [f"BRAND: {brand}", f"CONTAINS: {ingredient}", f"STRENGTH: {strength}",
             f"BATCH: {batch}", f"EXP: {expiry}", "MFG BY: TEST LABS"]
    text = "\n".join(lines)
    image = Image.new("RGB", (920, 470), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(font_path, 27)
    ink = "#777777" if degradation == "weak_contrast" else "black"
    for index, line in enumerate(lines):
        draw.text((28, 20 + index * 70), line, font=font, fill=ink)
    if degradation == "blur_light":
        image = image.filter(ImageFilter.GaussianBlur(1.3))
    elif degradation == "blur_heavy":
        image = image.filter(ImageFilter.GaussianBlur(3.0))
    elif degradation == "low_resolution":
        image = image.resize((300, 153))
    elif degradation == "rotation":
        image = image.rotate(7, fillcolor="white")
    elif degradation == "glare":
        ImageDraw.Draw(image).ellipse((310, 100, 700, 320), fill="#f7f7f7")
    elif degradation == "crop":
        image = image.crop((0, 130, 780, 470))
    expected = {"brand_name": brand, "ingredient": ingredient, "strength": strength,
                "batch": batch, "expiry": expiry, "manufacturer": "TEST LABS"}
    return image, text, expected


def export(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {"version": VERSION, "dataset": "synthetic text renderings only", "cases": []}
    for partition, cases in (("development", DEVELOPMENT), ("frozen", FROZEN)):
        for case in cases:
            image, text, expected = render(case)
            raw = directory / f"{case[0]}-raw.png"
            processed = directory / f"{case[0]}-processed.png"
            image.save(raw)
            gray = ImageOps.autocontrast(image.convert("L"))
            gray.resize((gray.width * 2, gray.height * 2)).filter(
                ImageFilter.UnsharpMask(radius=1.5, percent=130)).save(processed)
            manifest["cases"].append({"id": case[0], "partition": partition, "kind": case[5],
                "raw": str(raw), "processed": str(processed), "text": text, "expected": expected})
    path = directory / "manifest.json"
    path.write_text(json.dumps(manifest, indent=2) + "\n")
    return path


if __name__ == "__main__":
    import sys

    print(export(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="pt-m3-challenge-"))))
