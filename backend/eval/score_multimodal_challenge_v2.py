"""Score locally executed Tesseract.js outputs; preserve rejected/uncertain fields."""
from __future__ import annotations

import base64
import json
import statistics
import sys
from pathlib import Path

from rapidfuzz.distance import Levenshtein

from services.multimodal import assess_image, extract_printed_fields


def score(manifest_path: Path, output_path: Path) -> dict:
    manifest = json.loads(manifest_path.read_text())
    output = json.loads(output_path.read_text())
    recognized = {(row["id"], row["variant"]): row for row in output["rows"]}
    rows = []
    for entry in manifest["cases"]:
        if entry["partition"] != "frozen":
            continue
        quality = assess_image(base64.b64encode(Path(entry["raw"]).read_bytes()).decode())
        warnings = [finding.code for finding in quality.findings]
        for method, variant in (("E0_js_raw", "raw"), ("E1_js_preprocessed", "processed"),
                                ("E2_global_gate", "processed"), ("E3_preserve_uncertain", "processed")):
            engine = recognized[entry["id"], variant]
            extracted = {o.claim_type: o.normalized_value for o in extract_printed_fields(
                "synthetic", engine["text"], image_hash=quality.artifact_hash)}
            gated = method == "E2_global_gate" and any(code in {"low_resolution", "possible_blur"} for code in warnings)
            uncertain = method == "E3_preserve_uncertain" and bool(warnings)
            fields = {field: extracted.get(field) for field in entry["expected"]}
            correct = {field: value is not None and value.casefold() == entry["expected"][field].casefold()
                       for field, value in fields.items()}
            rows.append({"id": entry["id"], "kind": entry["kind"], "method": method,
                "fields": fields if not gated else {}, "expected": entry["expected"],
                "correct_accepted": sum(correct.values()) if not gated and not uncertain else 0,
                "incorrect_accepted": sum(v is not None and not correct[k] for k, v in fields.items()) if not gated and not uncertain else 0,
                "rejected_correct": sum(correct.values()) if gated else 0,
                "rejected_incorrect": sum(v is not None and not correct[k] for k, v in fields.items()) if gated else 0,
                "uncertain_observations": sum(v is not None for v in fields.values()) if uncertain else 0,
                "missing_extraction": sum(v is None for v in fields.values()),
                "exact_extracted": sum(correct.values()) if not gated else 0,
                "quality_warnings": warnings, "recognized": engine["text"],
                "character_errors": Levenshtein.distance(engine["text"].casefold(), entry["text"].casefold()),
                "word_errors": Levenshtein.distance(engine["text"].casefold().split(), entry["text"].casefold().split()),
                "latency_ms": engine["latency_ms"]})
    def aggregate(subset: list[dict]) -> dict:
        total = sum(len(row["expected"]) for row in subset)
        return {key: sum(row[key] for row in subset) for key in (
            "correct_accepted", "incorrect_accepted", "rejected_correct", "rejected_incorrect",
            "uncertain_observations", "missing_extraction")} | {
            "cases": len(subset), "exact_extraction_accuracy": round(sum(r["exact_extracted"] for r in subset) / total, 3),
            "field_coverage": round((total - sum(r["missing_extraction"] for r in subset) -
                                     sum(r["rejected_correct"] + r["rejected_incorrect"] for r in subset)) / total, 3),
            "mean_latency_ms": round(statistics.mean(r["latency_ms"] for r in subset), 1),
            "character_error_rate": round(sum(r["character_errors"] for r in subset) /
                                          sum(len(next(e["text"] for e in manifest["cases"] if e["id"] == r["id"])) for r in subset), 3),
            "word_error_rate": round(sum(r["word_errors"] for r in subset) /
                                     sum(len(next(e["text"].split() for e in manifest["cases"] if e["id"] == r["id"])) for r in subset), 3)}
    methods = {}
    for method in ("E0_js_raw", "E1_js_preprocessed", "E2_global_gate", "E3_preserve_uncertain"):
        subset = [row for row in rows if row["method"] == method]
        methods[method] = {"overall": aggregate(subset),
                           "clean": aggregate([r for r in subset if r["kind"] == "clean"]),
                           "degraded": aggregate([r for r in subset if r["kind"] != "clean"])}
    return {"version": manifest["version"], "dataset": manifest["dataset"],
            "browser_ui_executed": output["browser_ui_executed"], "worker_engine": output["engine"],
            "language_sha256": output["language_sha256"], "development_cases": sum(e["partition"] == "development" for e in manifest["cases"]),
            "frozen_cases": sum(e["partition"] == "frozen" for e in manifest["cases"]),
            "genuine_images": 0, "methods": methods, "rows": rows}


if __name__ == "__main__":
    print(json.dumps(score(Path(sys.argv[1]), Path(sys.argv[2])), indent=2))
