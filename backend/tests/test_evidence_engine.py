from datetime import date

import pytest

from services.evidence_engine import Observation, SourceClass, evaluate


def obs(i, claim, value, source=SourceClass.package, reviewed=True):
    return Observation(evidence_id=str(i), run_id="run-1", subject="package", claim_type=claim,
        original_value=value, normalized_value=value, source_class=source, source_id="fixture",
        review_status="reviewed" if reviewed else "unreviewed")


def test_conflicting_batch_and_unreliable_ocr_are_distinct():
    result = evaluate([obs(1, "batch", "A"), obs(2, "batch", "B", SourceClass.ocr)])
    assert result.findings[0].rule_id == "conflicting_batch"
    assert result.findings[0].possible is True
    assert result.findings[0].evidence_ids == ["1", "2"]


def test_regulator_match_requires_regulator_source():
    claim = "exact_product_batch_match"
    assert not evaluate([obs(1, "regulator_alert", claim, SourceClass.user)]).findings
    assert evaluate([obs(1, "regulator_alert", claim, SourceClass.regulator)]).findings[0].rule_id == "regulator_batch_alert"


def test_dates_and_serial_rejection_are_explainable():
    result = evaluate([obs(1, "manufactured", "2026-01-01"), obs(2, "expiry", "2025-01-01"),
                       obs(3, "serial_status", "rejected", SourceClass.manufacturer)], today=date(2026, 1, 2))
    assert {f.rule_id for f in result.findings} == {"expired", "mfg_after_expiry", "serial_rejected"}


def test_missing_data_only_suggests_relevant_capture():
    result = evaluate([])
    assert not result.findings
    assert "Confirm batch number on package" in result.suggested_actions
    assert "Confirm printed expiry date" in result.suggested_actions


def test_stable_order_and_bounded_unique_evidence():
    items = [obs(1, "batch", "A"), obs(2, "batch", "B"), obs(3, "gtin_check_digit", "invalid")]
    assert evaluate(items).model_dump() == evaluate(items).model_dump()
    with pytest.raises(ValueError):
        evaluate([items[0], items[0]])
    with pytest.raises(ValueError):
        evaluate([obs(i, "batch", "A") for i in range(129)])
