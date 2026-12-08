"""Versioned, deterministic evidence rules. No authenticity score is produced."""
from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

POLICY_VERSION = "2026-12-07.1"


class SourceClass(str, Enum):
    regulator = "authoritative_regulator"
    registry = "official_registry"
    manufacturer = "manufacturer_identifier_authority"
    licensed = "licensed_reference"
    package = "machine_readable_package"
    user = "user_observation"
    ocr = "ocr_extraction"
    ai = "ai_assisted_extraction"
    synthetic = "synthetic_test"
    community = "community"
    legacy = "legacy_migrated"


class Observation(BaseModel):
    evidence_id: str = Field(min_length=1, max_length=100)
    run_id: str = Field(min_length=1, max_length=100)
    subject: str = Field(min_length=1, max_length=120)
    claim_type: str = Field(min_length=1, max_length=80)
    original_value: str = Field(max_length=2048)
    normalized_value: str = Field(max_length=2048)
    source_class: SourceClass
    source_id: str = Field(min_length=1, max_length=160)
    source_revision: str | None = Field(default=None, max_length=80)
    acquired_at: str | None = None
    freshness: str = "unknown"
    extraction_method: str = "direct"
    extraction_version: str = "1"
    artifact_hash: str | None = None
    quality: str = "unreviewed"
    review_status: str = "unreviewed"


class Finding(BaseModel):
    rule_id: str
    policy_version: str = POLICY_VERSION
    severity: str
    interpretation: str
    evidence_ids: list[str]
    possible: bool = False


class EvidenceDecision(BaseModel):
    policy_version: str = POLICY_VERSION
    evaluated_on: date | None = None
    findings: list[Finding] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    suggested_actions: list[str] = Field(default_factory=list)
    requires_human_review: bool = True


_RULES = {
    "invalid_gtin": ("high", "Barcode check digit is invalid."),
    "conflicting_batch": ("high", "Batch numbers conflict."),
    "conflicting_expiry": ("high", "Expiry dates conflict."),
    "mfg_after_expiry": ("high", "Manufacturing date is after expiry."),
    "expired": ("high", "Printed expiry date has passed."),
    "regulator_batch_alert": ("critical", "Regulator alert matches product and batch."),
    "strength_mismatch": ("high", "Medicine strengths conflict."),
    "form_mismatch": ("high", "Dosage forms conflict."),
    "manufacturer_mismatch": ("high", "Manufacturer claims conflict."),
    "required_field_missing": ("medium", "A reviewed rule requires a missing field."),
    "serial_rejected": ("critical", "Identifier authority rejected the serial."),
    "identity_conflict": ("high", "Medicine identities conflict."),
}


def evaluate(observations: list[Observation], *, today: date | None = None,
             required_fields: tuple[str, ...] = ()) -> EvidenceDecision:
    """Evaluate only supplied observations. Unknown source coverage never implies clearance."""
    if len(observations) > 128:
        raise ValueError("at most 128 observations per decision")
    if len({o.evidence_id for o in observations}) != len(observations):
        raise ValueError("evidence identifiers must be unique")
    evaluation_date = today or date.today()
    groups: dict[str, list[Observation]] = {}
    for item in observations:
        groups.setdefault(item.claim_type, []).append(item)
    findings: list[Finding] = []

    def add(rule: str, items: list[Observation]) -> None:
        severity, wording = _RULES[rule]
        possible = any(o.source_class in {SourceClass.ocr, SourceClass.ai, SourceClass.user} or o.review_status != "reviewed" for o in items)
        findings.append(Finding(rule_id=rule, severity=severity, interpretation=wording,
                                evidence_ids=sorted(o.evidence_id for o in items), possible=possible))

    for claim, rule in (("batch", "conflicting_batch"), ("expiry", "conflicting_expiry"),
                        ("strength", "strength_mismatch"), ("dosage_form", "form_mismatch"),
                        ("manufacturer", "manufacturer_mismatch"), ("identity", "identity_conflict")):
        items = groups.get(claim, [])
        if len({o.normalized_value for o in items if o.normalized_value}) > 1:
            add(rule, items)
    for claim, expected, rule in (("gtin_check_digit", "invalid", "invalid_gtin"),
                                  ("serial_status", "rejected", "serial_rejected")):
        for item in groups.get(claim, []):
            authority = SourceClass.manufacturer if claim == "serial_status" else SourceClass.package
            if item.normalized_value == expected and item.source_class == authority:
                add(rule, [item])
    for item in groups.get("regulator_alert", []):
        if item.normalized_value == "exact_product_batch_match" and item.source_class == SourceClass.regulator:
            add("regulator_batch_alert", [item])
    for item in groups.get("expiry", []):
        try:
            if date.fromisoformat(item.normalized_value) < evaluation_date:
                add("expired", [item])
        except ValueError:
            pass
    for mfg in groups.get("manufactured", []):
        for expiry in groups.get("expiry", []):
            try:
                if date.fromisoformat(mfg.normalized_value) > date.fromisoformat(expiry.normalized_value):
                    add("mfg_after_expiry", [mfg, expiry])
            except ValueError:
                pass
    missing = sorted(field for field in required_fields if not groups.get(field))
    for field in missing:
        policy_evidence = [o for o in groups.get("policy_requirement", []) if o.normalized_value == field]
        if policy_evidence:
            add("required_field_missing", policy_evidence)
    actions = [f"Provide {field.replace('_', ' ')}" for field in missing]
    if not groups.get("batch"):
        actions.append("Confirm batch number on package")
    if not groups.get("expiry"):
        actions.append("Confirm printed expiry date")
    findings.sort(key=lambda f: (f.rule_id, f.evidence_ids))
    return EvidenceDecision(evaluated_on=evaluation_date, findings=findings, missing_evidence=missing, suggested_actions=actions)
