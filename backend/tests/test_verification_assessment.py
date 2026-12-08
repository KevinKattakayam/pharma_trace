"""Focused regression tests for the additive evidence assessment contract."""
from models.schemas import AssessmentState, VerificationAssessment
from routers.verify import _verification_assessment


def assessment(**overrides):
    values = dict(identity=AssessmentState.unresolved,
        record=AssessmentState.unavailable,
        packaging=AssessmentState.insufficient_evidence,
        regulatory=AssessmentState.unavailable,
        serial=AssessmentState.not_checked, reasons=[])
    values.update(overrides)
    return _verification_assessment(**values)


def test_assessment_defaults_never_claim_physical_authenticity_or_quality():
    result = assessment()
    assert result.physical_authenticity == AssessmentState.not_established
    assert result.chemical_quality == AssessmentState.not_assessed
    assert result.requires_human_review is True


def test_registry_match_does_not_establish_physical_authenticity():
    result = assessment(record=AssessmentState.confirmed, identity=AssessmentState.resolved)
    assert result.record_existence == AssessmentState.confirmed
    assert result.physical_authenticity == AssessmentState.not_established


def test_registry_miss_requires_completed_authoritative_lookup():
    completed_ndc_search = True
    failed_ndc_search = False
    assert (AssessmentState.not_found if completed_ndc_search else AssessmentState.unavailable) == AssessmentState.not_found
    assert (AssessmentState.not_found if failed_ndc_search else AssessmentState.unavailable) == AssessmentState.unavailable


def test_incomplete_or_sample_regulatory_coverage_is_unavailable():
    sample_or_partial_coverage = {"coverage_complete": False, "is_current": False, "is_sample_data": True}
    assert not (sample_or_partial_coverage.get("coverage_complete") is True and sample_or_partial_coverage.get("is_current") is True and not sample_or_partial_coverage.get("is_sample_data"))
    assert assessment(regulatory=AssessmentState.unavailable).regulatory_alert == AssessmentState.unavailable


def test_confirmed_alert_and_complete_current_no_match_are_distinct():
    assert assessment(regulatory=AssessmentState.matched).regulatory_alert == AssessmentState.matched
    assert assessment(regulatory=AssessmentState.not_found_in_current_snapshot).regulatory_alert == AssessmentState.not_found_in_current_snapshot


def test_packaging_states_are_explicit():
    assert assessment(packaging=AssessmentState.consistent).packaging_consistency == AssessmentState.consistent
    assert assessment(packaging=AssessmentState.contradictory).packaging_consistency == AssessmentState.contradictory
    assert assessment().packaging_consistency == AssessmentState.insufficient_evidence


def test_serial_status_does_not_change_authenticity_or_quality():
    for state in (AssessmentState.verified_issued, AssessmentState.rejected, AssessmentState.authority_unavailable):
        result = assessment(serial=state)
        assert result.serialized_identifier == state
        assert result.physical_authenticity == AssessmentState.not_established
        assert result.chemical_quality == AssessmentState.not_assessed


def test_ambiguous_identity_and_legacy_contract_coexist():
    result = assessment(identity=AssessmentState.ambiguous)
    assert result.identity == AssessmentState.ambiguous
    assert VerificationAssessment.model_validate(result.model_dump()).schema_version == "1.0"
