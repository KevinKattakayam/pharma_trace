"""Atomic evidence run envelope using the existing cloud/local storage adapter."""
from __future__ import annotations

import json
import sqlite3

from models.exceptions import DatabaseWriteError
from models.schemas import VerificationAssessment
from services.adaptive_recovery import POLICY_VERSION as RECOVERY_POLICY_VERSION
from services.assessment_mapping import ASSESSMENT_MAPPING_VERSION, AssessmentInputs
from services.evidence_engine import EvidenceDecision, Observation
from services.pharma_identity import RESOLVER_VERSION
from services.supabase import get_supabase

IDENTITY_FIELDS = ("identifier", "brand_name", "generic_name", "strength", "dosage_form", "release_form", "manufacturer")
PRODUCT_FIELDS = ("identifier", "name", "ingredient", "strength", "dosage_form", "release_form",
                  "manufacturer", "jurisdiction", "source", "ingredient_strengths", "bundle_version",
                  "review_status", "freshness")
COVERAGE_FIELDS = ("status", "records", "months_covered", "earliest_month", "latest_month",
                   "datasets", "is_sample_data", "complete", "current", "limitations", "source_url")


def _identity_replay_inputs(context: dict) -> dict:
    captured = context.get("identity_input")
    resolution = context.get("identity_resolution") or {}
    if not isinstance(captured, dict) or not isinstance(resolution, dict):
        return {}
    selected = {key: captured[key] for key in IDENTITY_FIELDS if key in captured and captured[key] is not None}
    if any(not isinstance(value, str) or len(value) > 160 for value in selected.values()):
        raise ValueError("identity replay input exceeds field bound")
    candidates = resolution.get("candidates") or []
    if not isinstance(candidates, list) or len(candidates) > 20:
        raise ValueError("identity candidate snapshot exceeds bound")
    products = []
    for candidate in candidates:
        if not isinstance(candidate, dict) or not isinstance(candidate.get("product"), dict):
            raise ValueError("invalid identity candidate snapshot")
        product = {key: value for key, value in candidate["product"].items() if key in PRODUCT_FIELDS}
        if len(json.dumps(product, ensure_ascii=False).encode()) > 4096:
            raise ValueError("identity candidate exceeds bound")
        products.append(json.loads(json.dumps(product, ensure_ascii=False, allow_nan=False)))
    return {"identity_input": selected,
            "identity_candidate_products": products}


async def save_run(run_id: str, observations: list[Observation], decision: EvidenceDecision,
                   assessment: VerificationAssessment, *, user_id: str | None, clinic_id: str | None,
                   parent_run_id: str | None = None, input_fingerprint: str | None = None,
                   attempts: dict[str, int] | None = None, context: dict | None = None,
                   created_at: str | None = None,
                   required_fields: tuple[str, ...] = ()) -> dict:
    if any(o.run_id != run_id for o in observations):
        raise ValueError("observation run mismatch")
    if len(observations) > 128:
        raise ValueError("too many observations")
    context = dict(context or {})
    if "identity_resolution" in context:
        try:
            context["identity_resolution"] = json.loads(json.dumps(context["identity_resolution"],
                                                                  ensure_ascii=False, allow_nan=False))
        except (TypeError, ValueError) as exc:
            raise ValueError("identity resolution context is not JSON-compatible") from exc
    if isinstance(context.get("source_coverage"), dict):
        context["source_coverage"] = {key: context["source_coverage"][key]
                                      for key in COVERAGE_FIELDS if key in context["source_coverage"]}
    replay_inputs = _identity_replay_inputs(context)
    if replay_inputs:
        context["identity_input"] = replay_inputs["identity_input"]
    assessment_inputs = context.get("assessment_inputs")
    if assessment_inputs is not None:
        assessment_inputs = AssessmentInputs.model_validate(assessment_inputs).model_dump(mode="json")
        context["assessment_inputs"] = assessment_inputs
    row = {"id": run_id, "user_id": user_id, "clinic_id": clinic_id,
           "schema_version": assessment.schema_version, "policy_version": decision.policy_version,
           "observations": [o.model_dump(mode="json") for o in observations],
           "decision": decision.model_dump(mode="json"), "assessment": assessment.model_dump(mode="json")}
    if parent_run_id:
        row.update(parent_run_id=parent_run_id, input_fingerprint=input_fingerprint, attempts=attempts or {})
    catalog_versions = sorted({str(c.get("product", {}).get("bundle_version"))
        for c in context.get("identity_resolution", {}).get("candidates", [])
        if isinstance(c, dict) and c.get("product", {}).get("bundle_version")})
    replay = {"format_version": "1", "decision_scope": "deterministic_rules",
              "rule_policy_version": decision.policy_version,
              "identity_resolver_version": RESOLVER_VERSION,
              "adaptive_recovery_policy_version": RECOVERY_POLICY_VERSION,
              "reference_catalog_versions": catalog_versions,
              "evaluated_on": decision.evaluated_on.isoformat() if decision.evaluated_on else None,
              "required_fields": sorted(required_fields),
              "source_revisions": sorted({o.source_revision for o in observations if o.source_revision}),
              "source_coverage": context.get("source_coverage", "unknown"),
              "assessment_mapping_version": ASSESSMENT_MAPPING_VERSION if assessment_inputs else None,
              "assessment_inputs": assessment_inputs,
              **replay_inputs}
    row["context"] = {**context, "replay": replay}
    if created_at:
        row["created_at"] = created_at
    ids = {o.evidence_id for o in observations}
    if len(ids) != len(observations) or any(not set(f.evidence_ids) <= ids for f in decision.findings):
        raise ValueError("invalid evidence references")
    if len(json.dumps(row, ensure_ascii=False).encode()) > 256_000:
        raise ValueError("evidence run exceeds size limit")
    client = get_supabase()
    # Insert first. Both databases enforce uniqueness, including across workers.
    try:
        await client.insert("evidence_runs", row)
    except (sqlite3.IntegrityError, DatabaseWriteError):
        # An identical committed write can be acknowledged after a lost response.
        # Scope recovery to the authenticated owner and compare the entire payload.
        existing = await read_run(run_id, user_id=user_id, clinic_id=clinic_id)
        if existing is None:
            raise
        if parent_run_id and input_fingerprint and existing.get("parent_run_id") == parent_run_id and existing.get("input_fingerprint") == input_fingerprint:
            return existing
        if any(existing.get(key) != value for key, value in row.items()):
            raise ValueError("conflicting evidence run retry") from None
    return row


async def read_run(run_id: str, *, user_id: str | None, clinic_id: str | None) -> dict | None:
    if not user_id:
        return None
    rows = await get_supabase().query("evidence_runs", filters={"id": run_id, "user_id": user_id}, limit=1)
    row = rows[0] if rows else None
    if row and row.get("clinic_id") != clinic_id:
        return None
    return row


async def read_child(parent_run_id: str, *, user_id: str | None, clinic_id: str | None) -> dict | None:
    if not user_id:
        return None
    rows = await get_supabase().query("evidence_runs", filters={"parent_run_id": parent_run_id, "user_id": user_id}, limit=1)
    row = rows[0] if rows else None
    return row if row and row.get("clinic_id") == clinic_id else None
