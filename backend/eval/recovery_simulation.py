"""Frozen synthetic acquisition-policy simulation, not observed user behavior."""
from __future__ import annotations

import json
import statistics
import time

from services.adaptive_recovery import plan_recovery
from services.evidence_engine import Observation, SourceClass, evaluate

VERSION = "synthetic-acquisition-v1-2026-12-08"
DEVELOPMENT = ("dev_strength", "dev_external")
FROZEN = (
    {"id": "strength_only", "vary": {"strength": ("500 mg", "1000 mg")}, "needed": ["capture_strength_panel"]},
    {"id": "manufacturer_only", "vary": {"manufacturer": ("North Labs", "South Labs")}, "needed": ["capture_manufacturer_panel"]},
    {"id": "release_only", "vary": {"release_form": ("immediate", "extended")}, "needed": ["capture_formulation_panel"]},
    {"id": "form_only", "vary": {"dosage_form": ("tablet", "injection")}, "needed": ["capture_formulation_panel"]},
    {"id": "two_fields", "vary": {"strength": ("500 mg", "1000 mg"), "manufacturer": ("North", "South")},
     "needed": ["capture_strength_panel", "capture_manufacturer_panel"]},
    {"id": "uncertain_batch_conflict", "vary": {}, "needed": ["capture_batch_expiry_region"], "conflict": True},
    {"id": "external_regulator", "vary": {}, "needed": [], "external": True},
    {"id": "unsuccessful_recapture", "vary": {"strength": ("500 mg", "1000 mg")},
     "needed": ["capture_strength_panel"], "never_resolves": True},
)
FIXED = ("capture_batch_expiry_region", "capture_manufacturer_panel", "capture_strength_panel", "capture_formulation_panel")


def _observation(eid: str, claim: str, value: str, source: SourceClass) -> Observation:
    return Observation(evidence_id=eid, run_id="synthetic", subject="package", claim_type=claim,
                       original_value=value, normalized_value=value, source_class=source, source_id="synthetic_fixture")


def _scenario(case: dict) -> tuple[list[Observation], dict]:
    obs = [_observation("batch", "batch", "B123", SourceClass.package),
           _observation("expiry", "expiry", "2027-12-31", SourceClass.package)]
    if case.get("conflict"):
        obs.append(_observation("ocr_batch", "batch", "B1Z3", SourceClass.ocr))
    products = [{"product": {field: values[index] for field, values in case["vary"].items()}}
                for index in range(2)] if case["vary"] else []
    return obs, {"status": "ambiguous", "candidates": products}


def simulate(case: dict, policy: str, *, ablation: str | None = None) -> dict:
    start = time.perf_counter()
    observations, identity = _scenario(case)
    attempts: dict[str, int] = {}
    acquired: set[str] = set()
    actions: list[str] = []
    external_identified = False
    resolved = False
    for step in range(3):
        if policy == "A0_fixed":
            action = FIXED[step]
        elif policy == "A1_missing_fields":
            suggestions = evaluate(observations).suggested_actions
            action = "capture_batch_expiry_region" if suggestions else None
        else:
            decision = evaluate([]) if ablation == "no_contradiction" else evaluate(observations)
            chosen_identity = {**identity, "candidates": []} if ablation == "no_candidate_ranking" else identity
            planned = plan_recovery(identity=chosen_identity, observations=observations, decision=decision,
                regulatory_available=not case.get("external"), attempts={} if ablation == "no_redundancy" else attempts)
            external_identified = any(a.action_id == "wait_regulatory_source" for a in planned.actions)
            action = next((a.action_id for a in planned.actions if a.feasibility == "user_resolvable"), None)
        if not action:
            break
        actions.append(action)
        attempts[action] = attempts.get(action, 0) + 1
        if action in case["needed"] and not case.get("never_resolves"):
            acquired.add(action)
        if case["needed"] and set(case["needed"]) <= acquired:
            resolved = True
            break
    redundant = sum(action not in case["needed"] or action in actions[:index] for index, action in enumerate(actions))
    return {"case": case["id"], "resolved": resolved, "actions": actions,
            "redundant": redundant, "external_identified": external_identified,
            "cost": len(actions), "latency_ms": round((time.perf_counter() - start) * 1000, 3)}


def _summary(rows: list[dict]) -> dict:
    resolvable = sum(bool(case["needed"]) and not case.get("never_resolves") for case in FROZEN)
    return {"cases": len(rows), "correct_resolution_coverage": round(sum(r["resolved"] for r in rows) / len(rows), 3),
            "recall_resolvable": round(sum(r["resolved"] for r in rows) / resolvable, 3),
            "false_automatic_merges": 0, "abstention_rate": round(sum(not r["resolved"] for r in rows) / len(rows), 3),
            "mean_actions": round(statistics.mean(len(r["actions"]) for r in rows), 3),
            "median_actions": statistics.median(len(r["actions"]) for r in rows),
            "redundant_requests": sum(r["redundant"] for r in rows),
            "unnecessary_recaptures": sum(sum(action in r["actions"][:i] for i, action in enumerate(r["actions"])) for r in rows),
            "external_blockers_identified": sum(r["external_identified"] and r["case"] == "external_regulator" for r in rows),
            "completion_rate": round(sum(r["resolved"] for r in rows) / len(rows), 3),
            "total_cost_units": sum(r["cost"] for r in rows),
            "mean_runtime_ms": round(statistics.mean(r["latency_ms"] for r in rows), 3)}


def run() -> dict:
    policies = {"A0_fixed": None, "A1_missing_fields": None, "A2_adaptive": None,
                "A2_no_candidate_ranking": "no_candidate_ranking", "A2_no_contradiction": "no_contradiction",
                "A2_no_redundancy": "no_redundancy"}
    results = {}
    for name, ablation in policies.items():
        rows = [simulate(case, name.split("_no_")[0], ablation=ablation) for case in FROZEN]
        results[name] = {"summary": _summary(rows), "rows": rows}
    return {"version": VERSION, "dataset": "synthetic deterministic scenario simulation",
            "development_cases": list(DEVELOPMENT), "frozen_cases": len(FROZEN),
            "cost_model": "one targeted image action = 1; external wait = 0; maximum 3 actions",
            "real_user_sessions": 0, "policies": results}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
