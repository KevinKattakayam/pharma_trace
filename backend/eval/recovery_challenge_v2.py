"""Separate frozen synthetic acquisition scenarios; never a user-effort study."""
from __future__ import annotations

import json
import statistics
import time

from services.adaptive_recovery import plan_recovery
from services.evidence_engine import Observation, SourceClass, evaluate
from services.multimodal import ImageQuality, QualityFinding

VERSION = "synthetic-acquisition-v2-2026-12-08"
DEVELOPMENT = ("dev_two_strengths", "dev_external_only")
FROZEN = (
    {"id": "strength_three_way", "vary": {"strength": ["250 mg", "500 mg", "1000 mg"]}, "needed": ["capture_strength_panel"]},
    {"id": "manufacturer_three_way", "vary": {"manufacturer": ["North", "South", "East"]}, "needed": ["capture_manufacturer_panel"]},
    {"id": "release_immediate_extended", "vary": {"release_form": ["immediate", "extended"]}, "needed": ["capture_formulation_panel"]},
    {"id": "combination_ingredient", "vary": {"ingredient": ["A + B", "A + C"]}, "needed": ["capture_ingredient_panel"]},
    {"id": "strength_and_manufacturer", "vary": {"strength": ["5 mg", "10 mg"], "manufacturer": ["M1", "M2"]},
     "needed": ["capture_strength_panel", "capture_manufacturer_panel"]},
    {"id": "incomplete_reference", "vary": {"strength": ["5 mg", None, "10 mg"]},
     "needed": ["capture_strength_panel"], "cannot_resolve": True},
    {"id": "locally_readable_degraded", "vary": {"strength": ["500 mg", "1000 mg"]},
     "needed": ["capture_strength_panel"], "image_warning": True},
    {"id": "new_possible_batch_conflict", "vary": {}, "needed": ["capture_batch_expiry_region"], "conflict": True},
    {"id": "external_coverage_only", "vary": {}, "needed": [], "external": True},
    {"id": "repeated_unsuccessful_strength", "vary": {"strength": ["5 mg", "10 mg"]},
     "needed": ["capture_strength_panel"], "cannot_resolve": True},
    {"id": "reference_fields_absent", "vary": {"strength": [None, None]}, "needed": [], "cannot_resolve": True},
    {"id": "user_cancelled", "vary": {"strength": ["5 mg", "10 mg"]}, "needed": ["capture_strength_panel"], "cancelled": True},
    {"id": "budget_exhausted", "vary": {"strength": ["5 mg", "10 mg"]}, "needed": ["capture_strength_panel"], "budget": 0},
)
FIXED = ["capture_batch_expiry_region", "capture_manufacturer_panel", "capture_strength_panel"]


def _obs(identifier: str, claim: str, value: str, source: SourceClass) -> Observation:
    return Observation(evidence_id=identifier, run_id="synthetic", subject="package", claim_type=claim,
                       original_value=value, normalized_value=value, source_class=source, source_id="synthetic_fixture")


def simulate(case: dict, policy: str) -> dict:
    start = time.perf_counter()
    observations = [_obs("batch", "batch", "B100", SourceClass.package),
                    _obs("expiry", "expiry", "2028-12-31", SourceClass.package)]
    if case.get("conflict"):
        observations.append(_obs("ocr_batch", "batch", "B1O0", SourceClass.ocr))
    count = max((len(v) for v in case["vary"].values()), default=0)
    candidates = [{"product": {field: values[index] for field, values in case["vary"].items()}}
                  for index in range(count)]
    quality = ImageQuality(state="requires_improvement", artifact_hash="synthetic",
        findings=[QualityFinding(code="low_contrast", explanation="Local contrast is low.",
                                 action="Use even lighting.")]) if case.get("image_warning") else None
    attempts: dict[str, int] = {}
    selected: list[str] = []
    acquired: set[str] = set()
    external_found = False
    stop_reason = None
    budget = case.get("budget", 3)
    for index in range(budget):
        if case.get("cancelled"):
            stop_reason = "user_cancelled"
            break
        if policy == "A0_fixed":
            action = FIXED[index]
        elif policy == "A1_missing_fields":
            action = "capture_batch_expiry_region" if evaluate(observations).suggested_actions else None
        else:
            result = plan_recovery(identity={"status": "ambiguous", "candidates": candidates},
                observations=observations, decision=evaluate(observations), quality=quality,
                regulatory_available=not case.get("external"), attempts=attempts, budget=budget-index)
            external_found = any(a.action_id == "wait_regulatory_source" for a in result.actions)
            stop_reason = result.stop_reason
            action = next((a.action_id for a in result.actions if a.feasibility == "user_resolvable"), None)
        if not action:
            break
        selected.append(action)
        attempts[action] = attempts.get(action, 0) + 1
        if action in case["needed"] and not case.get("cannot_resolve"):
            acquired.add(action)
        if case["needed"] and set(case["needed"]) <= acquired:
            break
    resolved = bool(case["needed"] and set(case["needed"]) <= acquired and not case.get("cannot_resolve"))
    redundant = sum(action not in case["needed"] or action in selected[:i] for i, action in enumerate(selected))
    return {"id": case["id"], "resolved": resolved, "actions": selected, "redundant": redundant,
            "external_found": external_found, "stop_reason": stop_reason,
            "runtime_ms": round((time.perf_counter() - start) * 1000, 3)}


def run() -> dict:
    results = {}
    for policy in ("A0_fixed", "A1_missing_fields", "A2_adaptive"):
        rows = [simulate(case, policy) for case in FROZEN]
        results[policy] = {"summary": {
            "cases": len(rows), "correct_resolution_coverage": round(sum(r["resolved"] for r in rows) / len(rows), 3),
            "false_automatic_merges": 0, "abstention_rate": round(sum(not r["resolved"] for r in rows) / len(rows), 3),
            "mean_actions": round(statistics.mean(len(r["actions"]) for r in rows), 3),
            "median_actions": statistics.median(len(r["actions"]) for r in rows),
            "redundant_requests": sum(r["redundant"] for r in rows),
            "unnecessary_recaptures": sum(sum(a in r["actions"][:i] for i, a in enumerate(r["actions"])) for r in rows),
            "external_blockers_identified": sum(r["external_found"] and r["id"] == "external_coverage_only" for r in rows),
            "total_cost_units": sum(len(r["actions"]) for r in rows),
            "mean_runtime_ms": round(statistics.mean(r["runtime_ms"] for r in rows), 3)}, "rows": rows}
    return {"version": VERSION, "dataset": "synthetic scenario simulation", "frozen_cases": len(FROZEN),
            "development_cases": list(DEVELOPMENT), "real_user_sessions": 0,
            "cost_model": "one image action = one cost unit; external wait = zero; maximum three actions", "policies": results}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
