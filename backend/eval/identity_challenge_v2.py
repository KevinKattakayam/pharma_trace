"""Version 2 frozen synthetic challenge; distinct development/evaluation product families.

B1 is the baseline commit's *offline CDSCO fuzzy tier* only. The legacy
RxNorm/vernacular/network cascade is not represented by this measurement.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, replace

from rapidfuzz import fuzz

from services.batch_alerts import AlertIndex, RegulatorAlert
from services.pharma_identity import Product, normalize_text, resolve
from services.reference_catalog import CATALOG_PATH, _retrieve

VERSION = "synthetic-challenge-v2-frozen-2026-12-08"
PRODUCTS = (
    Product("D1", "Delta", "ingredient d", "250 mg", "tablet", "immediate release", "Maker D", source="synthetic_test"),
    Product("D2", "Delta", "ingredient d", "500 mg", "tablet", "immediate release", "Maker D", source="synthetic_test"),
    Product("E1", "Echo", "ingredient e", "2 mg/ml", "solution", manufacturer="Maker E", source="synthetic_test"),
    Product("N1", "Nova", "ingredient n", "500 mg", "tablet", "immediate release", "Maker N", source="synthetic_test"),
    Product("N2", "Nova", "ingredient n", "1000 mg", "tablet", "immediate release", "Maker N", source="synthetic_test"),
    Product("N3", "Nova", "ingredient n", "500 mg", "tablet", "extended release", "Maker N", source="synthetic_test"),
    Product("N4", "Nova", "ingredient n", "500 mg", "injection", manufacturer="Maker N", source="synthetic_test"),
    Product("N5", "Nova", "ingredient n", "500 mg", "tablet", "immediate release", "Other Maker", source="synthetic_test"),
    Product("V1", "Nove", "ingredient v", "500 mg", "tablet", manufacturer="Maker V", source="synthetic_test"),
    Product("L1", "Lumen", "ingredient l", "5 mg/ml", "solution", manufacturer="Maker L", source="synthetic_test"),
    Product("L2", "Lumen", "ingredient l", "5 mg", "tablet", manufacturer="Maker L", source="synthetic_test"),
    Product("C1", "Combi", "ingredient a + ingredient b", dosage_form="tablet", manufacturer="Maker C", source="synthetic_test",
            ingredient_strengths=(("ingredient a", "5 mg"), ("ingredient b", "10 mg"))),
    Product("C2", "Combi", "ingredient a + ingredient b", dosage_form="tablet", manufacturer="Maker C", source="synthetic_test",
            ingredient_strengths=(("ingredient a", "10 mg"), ("ingredient b", "5 mg"))),
    Product("C3", "Combi", "ingredient a + ingredient c", dosage_form="tablet", manufacturer="Maker C", source="synthetic_test"),
)


@dataclass(frozen=True)
class Case:
    name: str
    query: Product
    expected: str | None
    category: str
    partition: str = "evaluation"
    corpus_available: bool = True


CASES = (
    Case("dev_exact", Product("D1", "Delta"), "D1", "identifier", "development"),
    Case("dev_strength", Product("", "Delta", "ingredient d", "500 mg", "tablet", "immediate release", "Maker D"), "D2", "strength", "development"),
    Case("dev_missing", Product("", "Delta"), None, "missing_fields", "development"),
    Case("dev_concentration", Product("", "Echo", "ingredient e", "2 mg/ml", "solution", manufacturer="Maker E"), "E1", "concentration", "development"),
    Case("eval_identifier", Product("N1", "Nova"), "N1", "identifier"),
    Case("eval_identifier_conflict", Product("wrong", "Nova", "ingredient n", "500 mg", "tablet", "immediate release", "Maker N"), None, "identifier_conflict"),
    Case("eval_500", Product("", "Nova", "ingredient n", "500 mg", "tablet", "immediate release", "Maker N"), "N1", "strength"),
    Case("eval_1000", Product("", "Nova", "ingredient n", "1000 mg", "tablet", "immediate release", "Maker N"), "N2", "strength"),
    Case("eval_equivalent_0_5g", Product("", "Nova", "ingredient n", "0.5 g", "tablet", "immediate release", "Maker N"), "N1", "unit_equivalence"),
    Case("eval_er", Product("", "Nova", "ingredient n", "500 mg", "tablet", "extended release", "Maker N"), "N3", "release_form"),
    Case("eval_injection", Product("", "Nova", "ingredient n", "500 mg", "injection", manufacturer="Maker N"), "N4", "dosage_form"),
    Case("eval_manufacturer", Product("", "Nova", "ingredient n", "500 mg", "tablet", "immediate release", "Other Maker"), "N5", "manufacturer"),
    Case("eval_name_neighbor", Product("", "Nove", "ingredient v", "500 mg", "tablet", manufacturer="Maker V"), "V1", "similar_name"),
    Case("eval_concentration", Product("", "Lumen", "ingredient l", "5 mg/ml", "solution", manufacturer="Maker L"), "L1", "concentration"),
    Case("eval_total_quantity", Product("", "Lumen", "ingredient l", "5 mg", "tablet", manufacturer="Maker L"), "L2", "concentration"),
    Case("eval_combo_a", Product("", "Combi", "ingredient b + ingredient a", dosage_form="tablet", manufacturer="Maker C",
                                    ingredient_strengths=(("ingredient b", "10 mg"), ("ingredient a", "5 mg"))), "C1", "combination"),
    Case("eval_combo_b", Product("", "Combi", "ingredient a + ingredient b", dosage_form="tablet", manufacturer="Maker C",
                                    ingredient_strengths=(("ingredient a", "10 mg"), ("ingredient b", "5 mg"))), "C2", "combination"),
    Case("eval_combo_wrong_ingredient", Product("", "Combi", "ingredient a + ingredient c", dosage_form="tablet", manufacturer="Maker C"), "C3", "combination"),
    Case("eval_missing_strength", Product("", "Nova", "ingredient n", dosage_form="tablet"), None, "missing_fields"),
    Case("eval_missing_manufacturer", Product("", "Nova", "ingredient n", "500 mg", "tablet", "immediate release"), None, "missing_fields"),
    Case("eval_missing_release", Product("", "Nova", "ingredient n", "500 mg", "tablet", manufacturer="Maker N"), None, "missing_fields"),
    Case("eval_ocr_corrupt", Product("", "N0va", "ingredient n", "500 mg", "tablet", "immediate release", "Maker N"), "N1", "ocr_corruption"),
    Case("eval_ocr_wrong_strength", Product("", "N0va", "ingredient n", "1000 mg", "tablet", "immediate release", "Maker N"), "N2", "ocr_corruption"),
    Case("eval_name_only", Product("", "Nove"), None, "missing_fields"),
    Case("eval_unknown_name", Product("", "Novel", "unknown", "500 mg", "tablet"), None, "unknown"),
    Case("eval_unavailable_catalog", Product("", "Nova", "ingredient n", "500 mg", "tablet"), None, "retrieval_failure", corpus_available=False),
)


def _predict(query: Product, products: tuple[Product, ...], system: str) -> tuple[str | None, list[str]]:
    if not products:
        return None, []
    if system == "B0":
        ids = [p.identifier for p in products if query.identifier and p.identifier == query.identifier]
        if ids:
            return ids[0], ids
        names = [p.identifier for p in products if query.name and normalize_text(p.name) == normalize_text(query.name)]
        return (names[0] if names else None), names[:5]
    if system == "B1_offline_tier":
        ranked = sorted(((fuzz.token_sort_ratio(query.name, p.name), p.identifier) for p in products),
                        key=lambda item: (-item[0], item[1]))
        return (ranked[0][1] if ranked and ranked[0][0] >= 80 else None), [item[1] for item in ranked[:5]]
    force = system == "P1_no_abstention"
    if system == "P1_no_strength":
        query = replace(query, strength="", ingredient_strengths=())
    elif system == "P1_no_formulation":
        query = replace(query, dosage_form="", release_form="")
    elif system == "P1_no_manufacturer":
        query = replace(query, manufacturer="")
    decision = resolve(query, products, limit=5)
    ids = [item.product.identifier for item in decision.candidates]
    return (ids[0] if ids and (force or decision.status == "resolved") else None), ids


def _metrics(cases: tuple[Case, ...], system: str) -> dict:
    rows = []
    total_ms = 0.0
    for case in cases:
        products = PRODUCTS if case.corpus_available else ()
        start = time.perf_counter()
        prediction, top = _predict(case.query, products, system)
        total_ms += (time.perf_counter() - start) * 1000
        rows.append({"case": case.name, "category": case.category, "expected": case.expected,
                     "predicted": prediction, "top5": top, "correct": prediction == case.expected})
    resolved = sum(row["predicted"] is not None for row in rows)
    correct_resolved = sum(row["predicted"] is not None and row["correct"] for row in rows)
    positives = sum(row["expected"] is not None for row in rows)
    false_merge = sum(row["predicted"] is not None and not row["correct"] for row in rows)
    return {"cases": len(rows), "exact_accuracy": round(sum(row["correct"] for row in rows) / len(rows), 3),
            "correct_resolution_coverage": round(correct_resolved / len(rows), 3),
            "automatic_resolution_rate": round(resolved / len(rows), 3),
            "abstention_rate": round(1 - resolved / len(rows), 3),
            "false_automatic_merges": false_merge, "false_automatic_merge_rate": round(false_merge / len(rows), 3),
            "precision_auto_resolved": round(correct_resolved / resolved, 3) if resolved else None,
            "recall_expected_resolutions": round(correct_resolved / positives, 3) if positives else None,
            "top5_candidate_recall": round(sum(row["expected"] in row["top5"] for row in rows if row["expected"]) / positives, 3) if positives else None,
            "mean_latency_ms": round(total_ms / len(rows), 4), "errors": [row for row in rows if not row["correct"]], "rows": rows}


def run() -> dict:
    evaluation = tuple(case for case in CASES if case.partition == "evaluation")
    development = tuple(case for case in CASES if case.partition == "development")
    systems = ("B0", "B1_offline_tier", "P1", "P1_no_strength", "P1_no_formulation", "P1_no_manufacturer", "P1_no_abstention")
    alert = RegulatorAlert("B1", "Nova", "nsq", "2025-01", manufacturer="Maker N",
                           dataset="regulator", source_revision="synthetic:r1", review_status="reviewed",
                           publication_status="published", manufacturer_confirmed=True)
    index = AlertIndex([alert]).build()
    regulatory_cases = (("B1", "Nova", "Maker N", True), ("B1", "Nove", "Maker N", False),
                        ("B1", "Nova", "Other Maker", False), ("B2", "Nova", "Maker N", False))
    false_regulatory = sum(index.match(batch, name, manufacturer=maker)["status"] == "match" and not expected
                           for batch, name, maker, expected in regulatory_cases)
    start = time.perf_counter()
    retrieval = _retrieve(CATALOG_PATH, identifier="", name="Paracetamol", ingredient="", limit=12)
    retrieval_ms = round((time.perf_counter() - start) * 1000, 3)
    return {"version": VERSION, "dataset": "synthetic challenge only", "reference_products": len(PRODUCTS),
            "development_cases": len(development), "frozen_evaluation_cases": len(evaluation),
            "source_derived_cases": 0, "independently_reviewed_real_cases": 0,
            "b1_scope": "Original baseline offline CDSCO token_sort_ratio tier; network cascade unavailable",
            "development": {name: _metrics(development, name) for name in systems},
            "evaluation": {name: _metrics(evaluation, name) for name in systems},
            "regulatory_synthetic_cases": len(regulatory_cases), "false_regulatory_matches": false_regulatory,
            "bundled_catalog_retrieval": {"query": "Paracetamol", "returned": len(retrieval), "latency_ms": retrieval_ms,
                                          "source": "bundled unreviewed catalog"}}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
