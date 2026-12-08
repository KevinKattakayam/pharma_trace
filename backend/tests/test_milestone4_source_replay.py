"""Stage-aware replay and eligible-source reassessment regression cases."""
from __future__ import annotations

import asyncio
import copy
import json
from datetime import date
from uuid import uuid4

from conftest import auth

from models.schemas import VerificationAssessment
from services.assessment_mapping import ASSESSMENT_MAPPING_VERSION, AssessmentInputs, derive_assessment
from services.evidence_engine import Observation, SourceClass, evaluate
from services.evidence_store import save_run
from services.pharma_identity import RESOLVER_VERSION, Product, resolve_observed
from services.portable_report import export_report, verify_report
from services.regulatory_snapshot import add_drafts, review_row, stage, transition
from services.verification_replay import compare_decisions, current_source_reassessment, historical_replay


def _run():
    identifier = str(uuid4())
    observation = Observation(evidence_id=f"{identifier}:batch", run_id=identifier,
                              subject="package", claim_type="batch", original_value="B1",
                              normalized_value="B1", source_class=SourceClass.user, source_id="test")
    decision = evaluate([observation], today=date(2026, 12, 8))
    captured = {"brand_name": "Medicine 500 mg", "generic_name": "Medicine",
                "strength": "500 mg", "dosage_form": "tablet"}
    product = Product("REF1", "Medicine 500 mg", "Medicine", "500 mg", "tablet",
                      manufacturer="Maker", source="test_reference", bundle_version="test-v1")
    identity = json.loads(json.dumps(resolve_observed(captured, None, catalog=[product])))
    return {"id": identifier, "policy_version": decision.policy_version,
            "observations": [observation.model_dump(mode="json")],
            "decision": decision.model_dump(mode="json"),
            "assessment": VerificationAssessment().model_dump(mode="json"),
            "context": {"identity_resolution": identity,
                        "replay": {"format_version": "1", "rule_policy_version": decision.policy_version,
                                   "evaluated_on": "2026-12-08", "required_fields": [],
                                   "identity_resolver_version": RESOLVER_VERSION,
                                   "identity_input": captured,
                                   "identity_candidate_products": [identity["candidates"][0]["product"]]}}}


def test_identity_ranking_replays_only_with_recorded_version_and_candidates():
    row = _run()
    replay = historical_replay(row)
    assert replay["status"] == "reproduced"
    assert replay["stages"]["identity_ranking"]["status"] == "reproduced"
    assert replay["stages"]["candidate_retrieval"]["status"] == "unavailable"
    assert replay["stages"]["assessment"]["status"] == "unavailable"
    older = copy.deepcopy(row)
    older["context"]["replay"].pop("identity_input")
    assert historical_replay(older)["stages"]["identity_ranking"]["status"] == "unavailable"


def test_assessment_replays_recorded_outcomes_without_negative_fallbacks():
    row = _run()
    inputs = AssessmentInputs(identity_status="resolved", registry_record_found=False,
                              registry_search_completed=False, packaging_consistent=False,
                              regulator_matched=False, serial_status="authority_unavailable")
    assessed = derive_assessment(inputs)
    assert assessed.record_existence.value == "unavailable"
    assert assessed.packaging_consistency.value == "insufficient_evidence"
    assert assessed.regulatory_alert.value == "unavailable"
    assert assessed.physical_authenticity.value == "not_established"
    row["assessment"] = assessed.model_dump(mode="json")
    row["context"]["replay"].update(assessment_mapping_version=ASSESSMENT_MAPPING_VERSION,
                                    assessment_inputs=inputs.model_dump(mode="json"))
    assert historical_replay(row)["stages"]["assessment"]["status"] == "reproduced"
    row["context"]["replay"]["assessment_mapping_version"] = "unavailable-old-mapping"
    assert historical_replay(row)["stages"]["assessment"]["status"] == "unavailable"


def test_new_replay_context_is_bounded_and_omits_private_catalog_path(monkeypatch):
    row = _run()
    class Storage:
        async def insert(self, _table, value):
            self.value = value
    storage = Storage()
    monkeypatch.setattr("services.evidence_store.get_supabase", lambda: storage)
    observations = [Observation.model_validate(o) for o in row["observations"]]
    result = asyncio.run(save_run(row["id"], observations,
        evaluate(observations, today=date(2026, 12, 8)), VerificationAssessment(),
        user_id="owner", clinic_id=None,
        context={"identity_resolution": row["context"]["identity_resolution"],
                 "identity_input": {**row["context"]["replay"]["identity_input"], "unrelated": "drop-me"},
                 "source_coverage": {"complete": False, "loaded_from": "/private/source.sqlite"}}))
    assert "unrelated" not in result["context"]["identity_input"]
    assert "loaded_from" not in result["context"]["source_coverage"]
    assert result["context"]["replay"]["identity_candidate_products"]
    assert historical_replay(result)["stages"]["identity_ranking"]["status"] == "reproduced"
    older = copy.deepcopy(row)
    older["context"]["replay"]["identity_resolver_version"] = "missing-old-binary"
    assert historical_replay(older)["stages"]["identity_ranking"]["status"] == "unavailable"


def test_comparison_marks_multiple_changed_inputs_without_single_cause_claim():
    before = _run()
    after = copy.deepcopy(before)
    after["observations"][0]["quality"] = "uncertain"
    after["context"]["replay"]["source_revisions"] = ["new-revision"]
    difference = compare_decisions(before, after)
    assert difference["attribution"] == "combined_changes"
    assert "changed_evidence_quality" in difference["causes_supported_by_inputs"]
    assert "changed_source_revision" in difference["causes_supported_by_inputs"]


def test_report_digest_covers_recorded_identity_and_source_context():
    report = export_report(_run())
    assert verify_report(report)["status"] == "unsigned"
    for key, replacement in (("identity_candidate_products", []), ("source_revisions", ["changed-revision"])):
        altered = copy.deepcopy(report)
        altered["payload"]["recorded_replay_context"][key] = replacement
        assert verify_report(altered)["status"] == "modified_report"


def test_current_source_reassessment_excludes_drafts_and_uses_published_revision(tmp_path, monkeypatch):
    row = _run()
    store = tmp_path / "sources.sqlite"
    url = "https://cdsco.gov.in/test.pdf"
    revision = stage(store, source_id="cdsco:test", source_url=url,
                     content=b"synthetic fixture", parser_version="test")["revision"]
    alert = {"product_name": "Medicine 500 mg", "batch_number": "B1", "manufacturer": "Maker",
             "manufacturer_confirmed": True, "strength": "500 mg", "dosage_form": "tablet",
             "category": "nsq", "alert_month": "2026-12",
             "source_url": url, "dataset": "regulator"}
    add_drafts(store, revision, [alert])
    transition(store, revision, "EXTRACTED_DRAFT", "extractor", role="extractor")
    async def candidates(**_):
        return [Product("REF1", "Medicine 500 mg", "Medicine", "500 mg", "tablet",
                        manufacturer="Maker", source="test_reference", bundle_version="test-v1")]
    monkeypatch.setattr("services.reference_catalog.retrieve_candidates", candidates)
    draft = asyncio.run(current_source_reassessment(row, as_of=date(2026, 12, 8), regulatory_store=store))
    assert draft["regulatory_status"] == "unavailable" and not draft["current_source_revisions"]
    review_row(store, revision, 1, alert, "reviewer", role="reviewer")
    transition(store, revision, "REVIEW_REQUIRED", "reviewer", role="reviewer")
    transition(store, revision, "APPROVED", "approver", role="approver")
    transition(store, revision, "PUBLISHED", "publisher", role="publisher")
    current = asyncio.run(current_source_reassessment(row, as_of=date(2026, 12, 8), regulatory_store=store))
    assert current["current_source_revisions"] == [revision]
    assert current["regulatory_status"] == "checked_limited_scope"
    assert current["regulatory_coverage"]["complete"] is False
    assert current["original_assessment"] == row["assessment"]
    assert current["reassessed_assessment"]["physical_authenticity"] == "not_established"
    assert current["reassessed_assessment"]["chemical_quality"] == "not_assessed"
    assert current["new_source_evidence_ids"]
    assert any(f["rule_id"] == "regulator_batch_alert" for f in current["reassessed_decision"]["findings"])
    assert asyncio.run(current_source_reassessment(row, as_of=date(2026, 12, 8),
                     regulatory_store=store, source_revision="unknown"))["regulatory_status"] == "unavailable"
    observed_alert = Observation(evidence_id=f"{row['id']}:alert", run_id=row["id"], subject="package",
                                 claim_type="regulator_alert", original_value="exact_product_batch_match",
                                 normalized_value="exact_product_batch_match", source_class=SourceClass.regulator,
                                 source_id="cdsco:test", source_revision=revision, review_status="reviewed")
    row["observations"].append(observed_alert.model_dump(mode="json"))
    row["decision"] = evaluate([Observation.model_validate(o) for o in row["observations"]],
                               today=date(2026, 12, 8)).model_dump(mode="json")
    row["context"]["replay"]["source_revisions"] = [revision]
    assert historical_replay(row, regulatory_store=store)["stages"]["regulatory_matching"]["status"] == "reproduced"
    assert historical_replay(row, regulatory_store=tmp_path / "missing.sqlite")["stages"]["regulatory_matching"]["status"] == "unavailable"
    newer = stage(store, source_id="cdsco:test", source_url=url,
                  content=b"changed synthetic fixture", parser_version="test")["revision"]
    add_drafts(store, newer, [{**alert, "batch_number": "B2"}])
    transition(store, newer, "EXTRACTED_DRAFT", "extractor", role="extractor")
    review_row(store, newer, 1, {**alert, "batch_number": "B2"}, "reviewer", role="reviewer")
    transition(store, newer, "REVIEW_REQUIRED", "reviewer", role="reviewer")
    transition(store, newer, "APPROVED", "approver", role="approver")
    transition(store, newer, "PUBLISHED", "publisher", role="publisher")
    assert historical_replay(row, regulatory_store=store)["stages"]["regulatory_matching"]["status"] == "reproduced"
    changed_source = asyncio.run(current_source_reassessment(row, as_of=date(2026, 12, 8), regulatory_store=store))
    assert changed_source["current_source_revisions"] == [newer]
    assert changed_source["reassessed_assessment"]["regulatory_alert"] == "unavailable"


def test_current_source_route_remains_owner_scoped_and_reports_unavailability(client, offline_externals):
    scan = client.post("/api/v1/verify/barcode", headers=auth("source-owner"),
                       json={"barcode": "(01)04006381333931(10)B100(17)291231"}).json()
    run_id = scan["evidence_reference"]
    endpoint = f"/api/v1/investigation/runs/{run_id}/reassess?as_of=2026-12-08&include_sources=true"
    assert client.get(endpoint).status_code == 401
    assert client.get(endpoint, headers=auth("different-user")).status_code == 404
    response = client.get(endpoint, headers=auth("source-owner"))
    assert response.status_code == 200
    result = response.json()
    assert result["mode"] == "current_sources" and result["regulatory_status"] == "unavailable"
    assert result["original_assessment"]["physical_authenticity"] == "not_established"
