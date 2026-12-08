"""Versioned, conservative mapping from recorded verification outcomes to assessment."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from models.schemas import AssessmentState, VerificationAssessment

ASSESSMENT_MAPPING_VERSION = "pt-assessment-mapping-1"


class AssessmentInputs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = ASSESSMENT_MAPPING_VERSION
    identity_status: str
    registry_record_found: bool = False
    registry_search_completed: bool = False
    packaging_conflict: bool = False
    packaging_consistent: bool = False
    regulator_matched: bool = False
    serial_status: str = "not_checked"
    reason_codes: list[str] = Field(default_factory=list, max_length=64)


def derive_assessment(values: AssessmentInputs | dict) -> VerificationAssessment:
    inputs = values if isinstance(values, AssessmentInputs) else AssessmentInputs.model_validate(values)
    if inputs.version != ASSESSMENT_MAPPING_VERSION:
        raise ValueError("assessment mapping implementation is unavailable")
    if inputs.identity_status not in {"resolved", "ambiguous", "unresolved"}:
        raise ValueError("invalid identity state")
    if inputs.serial_status not in {"verified_issued", "rejected", "authority_unavailable", "not_checked"}:
        raise ValueError("invalid serial state")
    if any(not isinstance(code, str) or len(code) > 100 for code in inputs.reason_codes):
        raise ValueError("invalid assessment reason code")
    return VerificationAssessment(
        identity=AssessmentState(inputs.identity_status),
        record_existence=AssessmentState.confirmed if inputs.registry_record_found else (
            AssessmentState.not_found if inputs.registry_search_completed else AssessmentState.unavailable),
        packaging_consistency=AssessmentState.contradictory if inputs.packaging_conflict else (
            AssessmentState.consistent if inputs.packaging_consistent else AssessmentState.insufficient_evidence),
        regulatory_alert=AssessmentState.matched if inputs.regulator_matched else AssessmentState.unavailable,
        serialized_identifier=AssessmentState(inputs.serial_status),
        reason_codes=list(dict.fromkeys(inputs.reason_codes)), requires_human_review=True,
    )
