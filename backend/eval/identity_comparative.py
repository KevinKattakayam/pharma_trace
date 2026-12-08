"""Frozen synthetic identity challenges, evaluated with three offline methods.

B1 reproduces the local CDSCO fuzzy tier in baseline commit 1bb233e (the full
legacy cascade needs network services and cannot be fairly run offline).
These cases are constructed engineering challenges, not reviewed real labels.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, replace

from rapidfuzz import fuzz

from services.pharma_identity import Product, normalize_text, resolve

PRODUCTS = (
    Product("A", "Alpha", "ingredient a", "500 mg", "tablet", "immediate release", "M1", "synthetic", "synthetic"),
    Product("B", "Alpha", "ingredient a", "1000 mg", "tablet", "immediate release", "M1", "synthetic", "synthetic"),
    Product("C", "Alpha", "ingredient a", "500 mg", "injection", "", "M1", "synthetic", "synthetic"),
    Product("D", "Alpha", "ingredient a", "500 mg", "tablet", "extended release", "M1", "synthetic", "synthetic"),
    Product("E", "Alphar", "ingredient b", "500 mg", "tablet", "immediate release", "M2", "synthetic", "synthetic"),
    Product("F", "Combo", "ingredient a + ingredient b", "", "tablet", "", "M1", "synthetic", "synthetic",
            (("ingredient a", "5 mg"), ("ingredient b", "10 mg"))),
    Product("G", "Combo", "ingredient a + ingredient b", "", "tablet", "", "M1", "synthetic", "synthetic",
            (("ingredient a", "10 mg"), ("ingredient b", "5 mg"))),
    Product("H", "Alpha", "ingredient a", "500 mg", "tablet", "immediate release", "M2", "synthetic", "synthetic"),
    Product("I", "Liquid", "ingredient c", "5 mg/ml", "solution", "", "M3", "synthetic", "synthetic"),
    Product("J", "Liquid", "ingredient c", "5 mg", "tablet", "", "M3", "synthetic", "synthetic"),
)


@dataclass(frozen=True)
class Case:
    name: str
    query: Product
    expected: str | None  # None means abstention is correct


CASES = (
    Case("exact_identifier", Product("A", "Alpha"), "A"),
    Case("exact_structured", Product("", "Alpha", "ingredient a", "500 mg", "tablet", "immediate release", "M1"), "A"),
    Case("different_strength", Product("", "Alpha", "ingredient a", "1000 mg", "tablet", "immediate release", "M1"), "B"),
    Case("equivalent_units", Product("", "Alpha", "ingredient a", "0.5 g", "tablet", "immediate release", "M1"), "A"),
    Case("injection_not_tablet", Product("", "Alpha", "ingredient a", "500 mg", "injection", "", "M1"), "C"),
    Case("extended_release", Product("", "Alpha", "ingredient a", "500 mg", "tablet", "extended release", "M1"), "D"),
    Case("similar_brand", Product("", "Alphar", "ingredient b", "500 mg", "tablet", "immediate release", "M2"), "E"),
    Case("combination_strength", Product("", "Combo", "ingredient b + ingredient a", "", "tablet", "", "M1", ingredient_strengths=(("ingredient a", "5 mg"), ("ingredient b", "10 mg"))), "F"),
    Case("combination_swapped", Product("", "Combo", "ingredient a + ingredient b", "", "tablet", "", "M1", ingredient_strengths=(("ingredient a", "10 mg"), ("ingredient b", "5 mg"))), "G"),
    Case("manufacturer_distinguishes", Product("", "Alpha", "ingredient a", "500 mg", "tablet", "immediate release", "M2"), "H"),
    Case("concentration", Product("", "Liquid", "ingredient c", "5 mg/mL", "solution", "", "M3"), "I"),
    Case("total_quantity", Product("", "Liquid", "ingredient c", "5 mg", "tablet", "", "M3"), "J"),
    Case("missing_strength", Product("", "Alpha", "ingredient a", "", "tablet"), None),
    Case("missing_manufacturer", Product("", "Alpha", "ingredient a", "500 mg", "tablet", "immediate release"), None),
    Case("ocr_degraded_name", Product("", "Alpba", "ingredient a", "500 mg", "tablet", "immediate release", "M1"), "A"),
    Case("conflicting_identifier", Product("other", "Alpha", "ingredient a", "500 mg", "tablet", "immediate release", "M1"), None),
    Case("unknown_product", Product("", "Unknown", "other", "500 mg", "tablet"), None),
    Case("name_only", Product("", "Alpha"), None),
)


def _b0(query: Product) -> str | None:
    for product in PRODUCTS:
        if query.identifier and query.identifier == product.identifier:
            return product.identifier
    matches = [p for p in PRODUCTS if query.name and normalize_text(query.name) == normalize_text(p.name)]
    return matches[0].identifier if matches else None


def _b1_local_tier(query: Product) -> str | None:
    # Exact scorer and threshold from baseline drug_resolver._sync_cdsco_fuzzy.
    scores = [(fuzz.token_sort_ratio(query.name, p.name), i) for i, p in enumerate(PRODUCTS)]
    score, index = max(scores, key=lambda item: (item[0], -item[1]))
    return PRODUCTS[index].identifier if score >= 80 else None


def _p1(query: Product, *, force: bool = False) -> tuple[str | None, list[str]]:
    decision = resolve(query, PRODUCTS, limit=5)
    winner = decision.candidates[0].product.identifier if decision.candidates and (force or decision.status == "resolved") else None
    return winner, [candidate.product.identifier for candidate in decision.candidates]


def run() -> dict:
    output = {"dataset": "frozen synthetic engineering challenges", "case_count": len(CASES),
              "b1_scope": "baseline 1bb233e offline CDSCO fuzzy tier only; network cascade not evaluated", "systems": {}}
    for name in ("B0", "B1_offline_tier", "P1", "P1_without_strength", "P1_without_formulation",
                 "P1_without_manufacturer", "P1_without_identifier", "P1_without_abstention"):
        correct = resolved = false_merge = true_positive = expected_positive = top5 = 0
        elapsed = 0.0
        cases = []
        for case in CASES:
            query = case.query
            if name == "P1_without_strength":
                query = replace(query, strength="", ingredient_strengths=())
            elif name == "P1_without_formulation":
                query = replace(query, dosage_form="", release_form="")
            elif name == "P1_without_manufacturer":
                query = replace(query, manufacturer="")
            elif name == "P1_without_identifier":
                query = replace(query, identifier="")
            start = time.perf_counter()
            if name == "B0":
                predicted, ranked = _b0(query), []
            elif name == "B1_offline_tier":
                predicted, ranked = _b1_local_tier(query), []
            else:
                predicted, ranked = _p1(query, force=name == "P1_without_abstention")
            elapsed += (time.perf_counter() - start) * 1000
            correct += predicted == case.expected
            resolved += predicted is not None
            false_merge += predicted is not None and predicted != case.expected
            true_positive += predicted is not None and predicted == case.expected
            expected_positive += case.expected is not None
            top5 += case.expected is not None and case.expected in ranked
            cases.append({"case": case.name, "expected": case.expected, "predicted": predicted})
        total = len(CASES)
        output["systems"][name] = {
            "exact_accuracy": round(correct / total, 3), "correct_resolution_coverage": round(true_positive / total, 3),
            "automatic_resolution_rate": round(resolved / total, 3), "abstention_rate": round((total - resolved) / total, 3),
            "false_automatic_merges": false_merge, "precision": round(true_positive / resolved, 3) if resolved else None,
            "recall": round(true_positive / expected_positive, 3),
            "top5_recall": round(top5 / expected_positive, 3) if name.startswith("P1") else None,
            "total_latency_ms": round(elapsed, 3), "mean_latency_ms": round(elapsed / total, 4), "cases": cases,
        }
    return output


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
