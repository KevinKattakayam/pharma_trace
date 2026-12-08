"""Versioned synthetic engineering checks for replay stage classification.

These fixed cases are not pharmaceutical accuracy or clinical validation.
"""
from __future__ import annotations

import asyncio
import copy
import json
import statistics
import tempfile
import time
from datetime import date
from pathlib import Path

from models.schemas import VerificationAssessment
from services.assessment_mapping import ASSESSMENT_MAPPING_VERSION, AssessmentInputs, derive_assessment
from services.evidence_engine import Observation, SourceClass, evaluate
from services.pharma_identity import RESOLVER_VERSION, Product, resolve_observed
from services.regulatory_snapshot import add_drafts, review_row, stage, transition
from services.verification_replay import compare_decisions, counterfactual, current_source_reassessment, historical_replay

VERSION = "synthetic-m4-stage-engineering-2026-12-08-v1"


def fixture() -> dict:
    run = "synthetic-replay-v2"
    batch = Observation(evidence_id=f"{run}:batch", run_id=run, subject="package",
                        claim_type="batch", original_value="B1", normalized_value="B1",
                        source_class=SourceClass.synthetic, source_id="synthetic_fixture")
    captured = {"brand_name": "Medicine 500 mg", "generic_name": "Medicine",
                "strength": "500 mg", "dosage_form": "tablet"}
    product = Product("REF1", "Medicine 500 mg", "Medicine", "500 mg", "tablet",
                      manufacturer="Maker", source="synthetic_reference", bundle_version="synthetic-v1")
    identity = resolve_observed(captured, None, catalog=[product])
    decision = evaluate([batch], today=date(2026, 12, 8))
    return {"id": run, "policy_version": decision.policy_version,
            "observations": [batch.model_dump(mode="json")], "decision": decision.model_dump(mode="json"),
            "assessment": VerificationAssessment().model_dump(mode="json"),
            "context": {"identity_resolution": identity, "replay": {
                "format_version": "1", "rule_policy_version": decision.policy_version,
                "evaluated_on": "2026-12-08", "required_fields": [], "source_revisions": [],
                "identity_resolver_version": RESOLVER_VERSION, "identity_input": captured,
                "identity_candidate_products": [identity["candidates"][0]["product"]]}}}


def run() -> dict:
    base = fixture()
    cases = []
    def check(name, expected, call):
        start = time.perf_counter()
        try:
            actual = call()
        except (ValueError, TypeError, KeyError) as exc:
            actual = type(exc).__name__
        cases.append({"id": name, "expected": expected, "actual": actual,
                      "correct": actual == expected,
                      "latency_ms": round((time.perf_counter() - start) * 1000, 3)})
    check("rule_replay", "reproduced", lambda: historical_replay(base)["status"])
    check("identity_ranking", "reproduced", lambda: historical_replay(base)["stages"]["identity_ranking"]["status"])
    check("assessment_context_missing", "unavailable", lambda: historical_replay(base)["stages"]["assessment"]["status"])
    assessment_run = copy.deepcopy(base)
    assessment_inputs = AssessmentInputs(identity_status="resolved")
    assessment_run["assessment"] = derive_assessment(assessment_inputs).model_dump(mode="json")
    assessment_run["context"]["replay"].update(assessment_mapping_version=ASSESSMENT_MAPPING_VERSION,
        assessment_inputs=assessment_inputs.model_dump(mode="json"))
    check("assessment_mapping_reproduced", "reproduced", lambda: historical_replay(assessment_run)["stages"]["assessment"]["status"])
    check("candidate_retrieval_unavailable", "unavailable", lambda: historical_replay(base)["stages"]["candidate_retrieval"]["status"])
    no_input = copy.deepcopy(base)
    no_input["context"]["replay"].pop("identity_input")
    check("missing_identity_input", "unavailable", lambda: historical_replay(no_input)["stages"]["identity_ranking"]["status"])
    no_version = copy.deepcopy(base)
    no_version["context"]["replay"].pop("identity_resolver_version")
    check("missing_resolver_version", "unavailable", lambda: historical_replay(no_version)["stages"]["identity_ranking"]["status"])
    no_catalog = copy.deepcopy(base)
    no_catalog["context"]["replay"].pop("identity_candidate_products")
    check("missing_candidates", "unavailable", lambda: historical_replay(no_catalog)["stages"]["identity_ranking"]["status"])
    changed = copy.deepcopy(base)
    changed["context"]["replay"]["identity_candidate_products"][0]["strength"] = "1000 mg"
    check("changed_reference_candidate", "diverged", lambda: historical_replay(changed)["stages"]["identity_ranking"]["status"])
    old_rule = copy.deepcopy(base)
    old_rule["policy_version"] = "unavailable-policy"
    check("missing_rule_binary", "partial", lambda: historical_replay(old_rule)["status"])
    check("historical_source_unrecorded", "unavailable", lambda: historical_replay(base)["stages"]["regulatory_matching"]["status"])
    quality = copy.deepcopy(base)
    quality["observations"][0]["quality"] = "uncertain"
    check("changed_quality_attribution", "single_changed_input", lambda: compare_decisions(base, quality)["attribution"])
    combined = copy.deepcopy(quality)
    combined["context"]["replay"]["source_revisions"] = ["new"]
    check("combined_change_attribution", "combined_changes", lambda: compare_decisions(base, combined)["attribution"])
    check("hypothetical_isolation", True, lambda: counterfactual(base, edits=[{"evidence_id": base["observations"][0]["evidence_id"],
        "normalized_value": "B2"}], as_of=date(2026, 12, 8))["persisted"] is False and base["observations"][0]["normalized_value"] == "B1")
    with tempfile.TemporaryDirectory() as temporary:
        store = Path(temporary) / "synthetic-regulatory.sqlite"
        url = "https://cdsco.gov.in/synthetic-fixture.pdf"
        revision = stage(store, source_id="cdsco:test-fixture", source_url=url,
                         content=b"synthetic document fixture", parser_version="synthetic")["revision"]
        alert = {"product_name": "Medicine 500 mg", "batch_number": "B1", "manufacturer": "Maker",
                 "manufacturer_confirmed": True, "strength": "500 mg", "dosage_form": "tablet",
                 "category": "nsq", "alert_month": "2026-12", "source_url": url, "dataset": "regulator"}
        add_drafts(store, revision, [alert])
        transition(store, revision, "EXTRACTED_DRAFT", "extractor", role="extractor")
        check("draft_current_source_excluded", "unavailable", lambda: asyncio.run(current_source_reassessment(base,
            as_of=date(2026, 12, 8), regulatory_store=store))["regulatory_status"])
        check("draft_historical_source_excluded", "unavailable", lambda: historical_replay({**base,
            "context": {**base["context"], "replay": {**base["context"]["replay"], "source_revisions": [revision]}}},
            regulatory_store=store)["stages"]["regulatory_matching"]["status"])
        review_row(store, revision, 1, alert, "reviewer", role="reviewer")
        transition(store, revision, "REVIEW_REQUIRED", "reviewer", role="reviewer")
        transition(store, revision, "APPROVED", "approver", role="approver")
        transition(store, revision, "PUBLISHED", "publisher", role="publisher")
        check("published_current_source_limited", "checked_limited_scope", lambda: asyncio.run(current_source_reassessment(base,
            as_of=date(2026, 12, 8), regulatory_store=store))["regulatory_status"])
        check("wrong_selected_revision", "unavailable", lambda: asyncio.run(current_source_reassessment(base,
            as_of=date(2026, 12, 8), regulatory_store=store, source_revision="unknown"))["regulatory_status"])
    return {"version": VERSION, "data_class": "synthetic_engineering", "cases": cases,
            "correct": sum(case["correct"] for case in cases), "total": len(cases),
            "mean_latency_ms": round(statistics.mean(case["latency_ms"] for case in cases), 3)}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
