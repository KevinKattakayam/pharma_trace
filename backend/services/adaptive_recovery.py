"""Deterministic, candidate-aware requests for additional evidence."""
from __future__ import annotations

from collections import Counter

from pydantic import BaseModel, Field

from services.evidence_engine import EvidenceDecision, Observation
from services.multimodal import ImageQuality

POLICY_VERSION = "adaptive-v1"
MAX_ATTEMPTS = 2


class RecoveryAction(BaseModel):
    action_id: str
    target_claim: str
    reason: str
    candidate_distinctions: list[str] = Field(default_factory=list)
    candidate_partitions: dict[str, int] = Field(default_factory=dict)
    candidates_with_field: int = 0
    total_candidates: int = 0
    contradiction_ids: list[str] = Field(default_factory=list)
    usefulness: str
    effort: str
    feasibility: str
    prior_attempts: int = 0
    instruction: str
    policy_version: str = POLICY_VERSION


class RecoveryPlan(BaseModel):
    policy_version: str = POLICY_VERSION
    stop_reason: str | None = None
    actions: list[RecoveryAction] = Field(default_factory=list)
    requires_human_review: bool = True


_FIELDS = {
    "strength": ("strength_panel", "Capture the ingredient and strength panel clearly."),
    "ingredient": ("ingredient_panel", "Capture the complete ingredient list clearly."),
    "dosage_form": ("formulation_panel", "Capture the dosage form and release wording."),
    "release_form": ("formulation_panel", "Capture the release formulation wording."),
    "manufacturer": ("manufacturer_panel", "Capture the manufacturer information panel."),
    "batch": ("batch_expiry_region", "Capture the batch and expiry region clearly."),
    "expiry": ("batch_expiry_region", "Capture the batch and expiry region clearly."),
}


def plan_recovery(*, identity: dict | None, observations: list[Observation],
                  decision: EvidenceDecision, quality: ImageQuality | None = None,
                  regulatory_available: bool = True, serial_available: bool = True,
                  attempts: dict[str, int] | None = None, cancelled: bool = False,
                  budget: int = 3) -> RecoveryPlan:
    attempts = attempts or {}
    if cancelled:
        return RecoveryPlan(stop_reason="user_cancelled")
    if budget <= 0:
        return RecoveryPlan(stop_reason="acquisition_budget_exhausted")
    hard = [f for f in decision.findings if not f.possible and f.severity in {"high", "critical"}]
    if hard:
        return RecoveryPlan(stop_reason="reliable_contradiction_requires_review")
    candidates = (identity or {}).get("candidates", [])[:20]
    products = [c.get("product", {}) for c in candidates]
    observed = {o.claim_type for o in observations if o.normalized_value and o.quality not in {"unreadable", "image_warning"}}
    possible = [f for f in decision.findings if f.possible]
    scored: list[tuple[int, RecoveryAction]] = []
    for field, (region, instruction) in _FIELDS.items():
        known_values = [str(p[field]).casefold() for p in products if p.get(field)]
        partitions = Counter(known_values)
        values = set(partitions)
        incomplete_reference = len(known_values) < len(products)
        distinguishes = (identity or {}).get("status") != "resolved" and len(values) > 1
        relevant = [f.rule_id for f in possible if field in f.rule_id or (field == "dosage_form" and "form" in f.rule_id)]
        missing = field not in observed
        if not (distinguishes or relevant or (missing and field in {"batch", "expiry"})):
            continue
        action_id = f"capture_{region}"
        previous = attempts.get(action_id, 0)
        if previous >= MAX_ATTEMPTS:
            continue
        score = ((5 if incomplete_reference else 8) if distinguishes else 0) + (6 if relevant else 0) + (2 if missing else 0) - previous * 4
        scored.append((score, RecoveryAction(action_id=action_id, target_claim=field,
            reason=("This field may distinguish known candidates; some reference records lack it." if incomplete_reference else
                    "This field distinguishes the listed candidates.") if distinguishes else
                   "Printed observations conflict and need confirmation." if relevant else "This field is missing.",
            candidate_distinctions=sorted(values)[:8] if distinguishes else [],
            candidate_partitions=dict(sorted(partitions.items())[:8]) if distinguishes else {},
            candidates_with_field=len(known_values), total_candidates=len(products),
            contradiction_ids=relevant, usefulness="high" if score >= 8 else "moderate",
            effort="one targeted image", feasibility="user_resolvable", prior_attempts=previous,
            instruction=instruction)))
    if quality and quality.state != "adequate_for_inspection":
        for finding in quality.findings:
            if finding.code in {"low_resolution", "low_contrast", "exposure", "possible_blur"}:
                action_id = "retake_relevant_region"
                if attempts.get(action_id, 0) < MAX_ATTEMPTS:
                    scored.append((7, RecoveryAction(action_id=action_id, target_claim="image_quality",
                        reason=finding.explanation, usefulness="moderate", effort="one targeted image",
                        feasibility="user_resolvable", prior_attempts=attempts.get(action_id, 0),
                        instruction=finding.action)))
                break
    # External blockers are never translated into photograph requests.
    if not regulatory_available:
        scored.append((1, RecoveryAction(action_id="wait_regulatory_source", target_claim="regulatory_alert",
            reason="The applicable regulatory source is unavailable or its coverage is unestablished.",
            usefulness="external_dependency", effort="source synchronization", feasibility="external_authority",
            instruction="Seek an authorized regulator update or human review.")))
    if not serial_available:
        scored.append((1, RecoveryAction(action_id="wait_serial_authority", target_claim="serial_status",
            reason="The issuer verification service is unavailable.", usefulness="external_dependency",
            effort="authority response", feasibility="external_authority",
            instruction="Retry issuer verification when the authority is available.")))
    # A region can answer two fields; ask once, retaining the higher-ranked reason.
    ranked = sorted(scored, key=lambda item: (-item[0], item[1].action_id, item[1].target_claim))
    unique = {}
    for _, action in ranked:
        unique.setdefault(action.action_id, action)
    actions = list(unique.values())[:max(0, min(budget, 5))]
    if actions:
        return RecoveryPlan(actions=actions)
    if (identity or {}).get("status") == "resolved":
        return RecoveryPlan(stop_reason="identity_claim_resolved")
    if attempts and max(attempts.values()) >= MAX_ATTEMPTS:
        return RecoveryPlan(stop_reason="repeated_acquisition_unhelpful")
    return RecoveryPlan(stop_reason="no_useful_user_action")
