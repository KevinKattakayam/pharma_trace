"""Bounded replay of stored observations and available versioned decision stages."""
from __future__ import annotations

import asyncio
from datetime import date
from hashlib import sha256
from pathlib import Path
from sqlite3 import Error as SQLiteError

from services.assessment_mapping import ASSESSMENT_MAPPING_VERSION, derive_assessment
from services.evidence_engine import POLICY_VERSION, EvidenceDecision, Observation, SourceClass, evaluate
from services.pharma_identity import RESOLVER_VERSION, Product, resolve_observed

MAX_LINEAGE = 4


def configured_regulatory_store() -> Path | None:
    from config import get_settings
    settings = get_settings()
    configured = settings.regulatory_store_path or settings.batch_alerts_data_path
    if not configured:
        return None
    path = Path(configured)
    return path if path.suffix in {".sqlite", ".db"} else None


def _observations(row: dict) -> list[Observation]:
    raw = row.get("observations")
    if not isinstance(raw, list) or len(raw) > 128:
        raise ValueError("missing or oversized observations")
    observations = [Observation.model_validate(item) for item in raw]
    ids = [item.evidence_id for item in observations]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate evidence identifiers")
    return observations


def _limitations(row: dict) -> list[str]:
    limitations = ["Original image extraction and external provider calls are not replayed.",
                   "Regulatory source search and coverage are not reconstructed by rule replay."]
    if any(o.get("artifact_hash") for o in row.get("observations", []) if isinstance(o, dict)):
        limitations.append("Image hashes do not provide inspectable original photographs.")
    if any(o.get("source_revision") is None for o in row.get("observations", []) if isinstance(o, dict)):
        limitations.append("At least one source revision is unknown; original source content cannot be independently checked.")
    return limitations


def _identity_stage(row: dict) -> dict:
    replay = (row.get("context") or {}).get("replay") or {}
    captured, products = replay.get("identity_input"), replay.get("identity_candidate_products")
    if replay.get("identity_resolver_version") != RESOLVER_VERSION:
        return {"status": "unavailable", "reason": "Recorded identity resolver implementation is unavailable."}
    if not isinstance(captured, dict) or not isinstance(products, list):
        return {"status": "unavailable", "reason": "Captured identity inputs or candidate snapshot were not recorded."}
    if len(products) > 20:
        return {"status": "unavailable", "reason": "Candidate snapshot exceeds replay bound."}
    try:
        candidates = [Product(**product) for product in products]
        resolved = resolve_observed(captured, None, catalog=candidates)
    except (TypeError, ValueError):
        return {"status": "unavailable", "reason": "Recorded candidate snapshot is invalid."}
    recorded = (row.get("context") or {}).get("identity_resolution") or {}
    same_status = resolved["status"] == recorded.get("status")
    same_candidates = [c["product"]["identifier"] for c in resolved["candidates"]] == [
        c.get("product", {}).get("identifier") for c in recorded.get("candidates", [])]
    return {"status": "reproduced" if same_status and same_candidates else "diverged",
            "scope": "recorded_candidate_ranking", "reproduced": same_status and same_candidates,
            "replayed_identity": resolved,
            "limitation": "Candidate retrieval from the complete historical corpus was not replayed."}


def _assessment_stage(row: dict) -> dict:
    replay = (row.get("context") or {}).get("replay") or {}
    if replay.get("assessment_mapping_version") != ASSESSMENT_MAPPING_VERSION:
        return {"status": "unavailable", "reason": "Recorded assessment mapping version is unavailable."}
    if not isinstance(replay.get("assessment_inputs"), dict):
        return {"status": "unavailable", "reason": "Assessment source outcomes were not recorded."}
    try:
        from models.schemas import VerificationAssessment
        assessed = derive_assessment(replay["assessment_inputs"])
        recorded = VerificationAssessment.model_validate(row["assessment"])
    except (KeyError, TypeError, ValueError):
        return {"status": "unavailable", "reason": "Recorded assessment inputs are invalid."}
    reproduced = assessed.model_dump(mode="json") == recorded.model_dump(mode="json")
    return {"status": "reproduced" if reproduced else "diverged", "reproduced": reproduced,
            "replayed_assessment": assessed.model_dump(mode="json"),
            "limitation": "Recorded registry, recall and serial outcomes are mapped, not re-queried from providers."}


def _historical_regulatory_stage(row: dict, store: Path | None) -> dict:
    from services.batch_alerts import AlertIndex, RegulatorAlert
    from services.regulatory_snapshot import published_revision_alerts

    revisions = (row.get("context") or {}).get("replay", {}).get("source_revisions") or []
    if not revisions:
        return {"status": "unavailable", "reason": "No consulted regulatory revision was recorded."}
    if store is None:
        return {"status": "unavailable", "reason": "Historical source revision store is unavailable."}
    try:
        if not store.is_file():
            return {"status": "unavailable", "reason": "Historical source revision store is unavailable."}
    except OSError:
        return {"status": "unavailable", "reason": "Historical source revision store is unavailable."}
    try:
        alerts = published_revision_alerts(store, revisions)
    except (SQLiteError, ValueError, TypeError):
        return {"status": "unavailable", "reason": "Historical source revision could not be read safely."}
    if not alerts:
        return {"status": "unavailable", "reason": "Recorded revisions have no eligible published records."}
    try:
        observations = _observations(row)
    except (TypeError, ValueError):
        return {"status": "unavailable", "reason": "Recorded observations are invalid."}
    batch = next((o.normalized_value for o in observations if o.claim_type == "batch" and o.normalized_value), None)
    identity = (row.get("context") or {}).get("identity_resolution") or {}
    if not batch or identity.get("status") != "resolved" or not identity.get("candidates"):
        return {"status": "unavailable", "reason": "Recorded batch or resolved product identity is missing."}
    product = identity["candidates"][0].get("product") or {}
    try:
        matching = AlertIndex(alerts=[RegulatorAlert.from_dict(a) for a in alerts]).build().match(
            batch, product_name=product.get("name"), generic_name=product.get("ingredient"),
            manufacturer=product.get("manufacturer"), strength=product.get("strength"),
            dosage_form=product.get("dosage_form"))
    except (TypeError, ValueError):
        return {"status": "unavailable", "reason": "Historical published records are invalid."}
    recorded = {o.source_revision for o in observations if o.claim_type == "regulator_alert" and o.source_revision}
    replayed = {m["source_revision"] for m in matching["matches"] if m["eligible"]}
    return {"status": "reproduced" if recorded == replayed else "diverged",
            "scope": "recorded_published_revisions", "recorded_revisions": sorted(recorded),
            "matched_revisions": sorted(replayed),
            "limitation": "Only the recorded published revisions and product/batch evidence were checked; historical source coverage is not reconstructed."}


def historical_replay(row: dict, *, regulatory_store: Path | None = None,
                      load_configured_source: bool = True) -> dict:
    if regulatory_store is None and load_configured_source:
        regulatory_store = configured_regulatory_store()
    replay = (row.get("context") or {}).get("replay") or {}
    result = {"mode": "historical", "scope": "recorded_observations_and_available_stages", "run_id": row.get("id"),
              "recorded_policy_version": row.get("policy_version"), "current_policy_version": POLICY_VERSION,
              "limitations": _limitations(row), "status": "partial", "reproduced": None,
              "stages": {"recorded_decision_inspection": {"status": "available"},
                         "identity_ranking": _identity_stage(row),
                         "candidate_retrieval": {"status": "unavailable", "reason": "Historical corpus snapshot was not retained."},
                         "regulatory_matching": _historical_regulatory_stage(row, regulatory_store),
                         "assessment": _assessment_stage(row),
                         "adaptive_recovery": {"status": "unavailable", "reason": "Original action inputs were not fully retained."}}}
    if replay.get("format_version") != "1" or not replay.get("evaluated_on"):
        result["limitations"].append("Historical replay inputs were not recorded for this run.")
        return result
    if replay.get("rule_policy_version") != row.get("policy_version") or row.get("policy_version") != POLICY_VERSION:
        result["limitations"].append("The recorded rule implementation version is unavailable.")
        return result
    try:
        observations = _observations(row)
        decision = evaluate(observations, today=date.fromisoformat(replay["evaluated_on"]),
                            required_fields=tuple(replay.get("required_fields") or ()))
        stored = EvidenceDecision.model_validate(row["decision"])
    except (KeyError, TypeError, ValueError) as exc:
        result["limitations"].append(f"Invalid recorded replay inputs: {type(exc).__name__}.")
        return result
    result["replayed_decision"] = decision.model_dump(mode="json")
    result["reproduced"] = decision.model_dump(mode="json") == stored.model_dump(mode="json")
    result["status"] = "reproduced" if result["reproduced"] else "diverged"
    result["stages"]["contradiction_rules"] = {"status": result["status"], "reproduced": result["reproduced"]}
    return result


def current_reassessment(row: dict, *, as_of: date) -> dict:
    observations = _observations(row)
    decision = evaluate(observations, today=as_of)
    return {"mode": "current_rules", "scope": "recorded_observations_only", "run_id": row.get("id"),
            "policy_version": POLICY_VERSION, "as_of": as_of.isoformat(),
            "decision": decision.model_dump(mode="json"),
            "limitations": _limitations(row) + ["Current external source content was not fetched or substituted.",
                "Reviewed regulatory field requirements were not inferred from historical data."]}


async def current_source_reassessment(row: dict, *, as_of: date,
                                      regulatory_store: Path | None = None,
                                      source_revision: str | None = None) -> dict:
    """Reassess stored observations against explicitly eligible local current data.

    No provider request or historical record mutation occurs. A candidate-only
    catalog and incomplete regulatory coverage cannot establish a negative alert.
    """
    from services.batch_alerts import AlertIndex, RegulatorAlert
    from services.reference_catalog import retrieve_candidates
    from services.regulatory_snapshot import published_alerts

    result = current_reassessment(row, as_of=as_of)
    result.update(mode="current_sources", scope="recorded_observations_and_eligible_local_sources",
                  original_assessment=row.get("assessment"),
                  original_policy_version=row.get("policy_version"),
                  original_source_revisions=(row.get("context") or {}).get("replay", {}).get("source_revisions", []))
    replay = (row.get("context") or {}).get("replay") or {}
    captured = replay.get("identity_input")
    if isinstance(captured, dict):
        catalog = await retrieve_candidates(identifier=str(captured.get("identifier") or ""),
                                            name=str(captured.get("brand_name") or ""),
                                            ingredient=str(captured.get("generic_name") or ""))
        result["identity_resolution"] = resolve_observed(captured, None, catalog=catalog)
        result["reference_catalog_versions"] = sorted({p.bundle_version for p in catalog if p.bundle_version})
        result["reference_status"] = "candidate_only" if catalog else "unavailable"
    else:
        result["identity_resolution"] = None
        result["reference_status"] = "unavailable"
        result["limitations"].append("Captured identity inputs were not recorded for source reassessment.")
    alerts = await asyncio.to_thread(published_alerts, regulatory_store) if regulatory_store else []
    if source_revision is not None:
        alerts = [a for a in alerts if a.get("source_revision") == source_revision]
    if not alerts:
        result.update(regulatory_status="unavailable", current_source_revisions=[], batch_alerts=None)
        from models.schemas import VerificationAssessment
        unavailable = VerificationAssessment.model_validate(row.get("assessment") or {}).model_dump(mode="json")
        unavailable.update(regulatory_alert="unavailable", requires_human_review=True,
                           physical_authenticity="not_established", chemical_quality="not_assessed")
        result["reassessed_assessment"] = VerificationAssessment.model_validate(unavailable).model_dump(mode="json")
        result["limitations"].append("No eligible published regulatory revision was available for the selected scope.")
        return result
    index = AlertIndex(alerts=[RegulatorAlert.from_dict(a) for a in alerts]).build()
    batch = next((o.normalized_value for o in _observations(row) if o.claim_type == "batch" and o.normalized_value), None)
    identity = result["identity_resolution"] or {}
    if batch and identity.get("status") == "resolved":
        product = identity["candidates"][0]["product"]
        matching = index.match(batch, product_name=product.get("name"),
                               generic_name=product.get("ingredient"),
                               manufacturer=product.get("manufacturer"),
                               strength=product.get("strength"), dosage_form=product.get("dosage_form"))
    else:
        matching = {"status": "insufficient_identity_or_batch", "matches": [], "coverage": index.coverage()}
    result.update(regulatory_status="checked_limited_scope", batch_alerts=matching,
                  current_source_revisions=sorted({a["source_revision"] for a in alerts}),
                  regulatory_coverage=index.coverage())
    from models.schemas import AssessmentState, VerificationAssessment

    original = VerificationAssessment.model_validate(row.get("assessment") or {})
    current_identity = (result.get("identity_resolution") or {}).get("status")
    assessment_values = original.model_dump(mode="json")
    assessment_values.update(identity=current_identity if current_identity in {"resolved", "ambiguous", "unresolved"} else "unresolved",
                             regulatory_alert="matched" if matching["status"] == "match" else "unavailable",
                             physical_authenticity=AssessmentState.not_established.value,
                             chemical_quality=AssessmentState.not_assessed.value,
                             requires_human_review=True)
    assessment_values["reason_codes"] = list(dict.fromkeys([*original.reason_codes, "CURRENT_SOURCE_REASSESSMENT"]))
    result["reassessed_assessment"] = VerificationAssessment.model_validate(assessment_values).model_dump(mode="json")
    original_observations = _observations(row)
    known_alert_revisions = {o.source_revision for o in original_observations if o.claim_type == "regulator_alert"}
    eligible_alerts = {(m["source_revision"], m["batch_number"], m["product_name"]): m
                       for m in matching["matches"] if m.get("eligible")
                       and m.get("source_revision") not in known_alert_revisions}
    new_alerts = [eligible_alerts[key] for key in sorted(eligible_alerts)]
    if len(original_observations) + len(new_alerts) <= 128:
        added = [Observation(evidence_id=f"{row['id']}:reassess:{sha256((m['source_revision'] + m['batch_number'] + m['product_name']).encode()).hexdigest()[:16]}",
                             run_id=row["id"], subject="medicine_package", claim_type="regulator_alert",
                             original_value="exact_product_batch_match", normalized_value="exact_product_batch_match",
                             source_class=SourceClass.regulator, source_id=m.get("source_id") or "published_regulator",
                             source_revision=m["source_revision"], review_status="reviewed") for m in new_alerts]
        result["reassessed_decision"] = evaluate([*original_observations, *added], today=as_of).model_dump(mode="json")
        result["new_source_evidence_ids"] = [item.evidence_id for item in added]
    else:
        result["limitations"].append("Source observations exceed the bounded decision limit; reassessed decision unavailable.")
    result["limitations"].append("Published records do not establish complete or current regulatory coverage.")
    return result


def counterfactual(row: dict, *, edits: list[dict], as_of: date) -> dict:
    if len(edits) > 16:
        raise ValueError("too many hypothetical edits")
    observations = _observations(row)
    by_id = {item.evidence_id: item for item in observations}
    seen = set()
    for edit in edits:
        identifier = edit["evidence_id"]
        if identifier in seen or identifier not in by_id:
            raise ValueError("unknown or duplicate hypothetical evidence reference")
        seen.add(identifier)
        value = edit.get("normalized_value")
        if not isinstance(value, str) or len(value) > 2048:
            raise ValueError("invalid hypothetical value")
        original = by_id[identifier]
        # An edit is a user hypothesis, never a new authoritative observation.
        by_id[identifier] = original.model_copy(update={"normalized_value": value,
            "source_class": SourceClass.user, "review_status": "unreviewed", "quality": "hypothetical"})
    decision = evaluate([by_id[item.evidence_id] for item in observations], today=as_of)
    return {"mode": "counterfactual", "hypothetical": True, "persisted": False,
            "run_id": row.get("id"), "edited_evidence_ids": sorted(seen),
            "decision": decision.model_dump(mode="json"),
            "limitations": _limitations(row) + ["Hypothetical inputs are not authoritative evidence."]}


def compare_decisions(before: dict, after: dict) -> dict:
    left = {o["evidence_id"]: o for o in before.get("observations", [])}
    right = {o["evidence_id"]: o for o in after.get("observations", [])}
    added = sorted(right.keys() - left.keys())
    removed = sorted(left.keys() - right.keys())
    changed = sorted(key for key in left.keys() & right.keys() if
                     any(left[key].get(field) != right[key].get(field) for field in
                         ("original_value", "normalized_value", "quality", "source_revision", "freshness")))
    fields = ("identity", "record_existence", "packaging_consistency", "regulatory_alert",
              "serialized_identifier", "supply_chain_provenance", "physical_authenticity",
              "chemical_quality", "requires_human_review")
    assessment_changes = [{"field": field, "before": (before.get("assessment") or {}).get(field),
                           "after": (after.get("assessment") or {}).get(field)} for field in fields
                          if (before.get("assessment") or {}).get(field) != (after.get("assessment") or {}).get(field)]
    before_findings = {f["rule_id"]: f for f in (before.get("decision") or {}).get("findings", [])}
    after_findings = {f["rule_id"]: f for f in (after.get("decision") or {}).get("findings", [])}
    finding_changes = [{"rule_id": key, "before": before_findings.get(key), "after": after_findings.get(key)}
                       for key in sorted(before_findings.keys() | after_findings.keys())
                       if before_findings.get(key) != after_findings.get(key)]
    before_context = before.get("context") or {}
    after_context = after.get("context") or {}
    before_replay = before_context.get("replay") or {}
    after_replay = after_context.get("replay") or {}
    identity_changes = {}
    for field in ("status", "candidates", "reason"):
        old = (before_context.get("identity_resolution") or {}).get(field)
        new = (after_context.get("identity_resolution") or {}).get(field)
        if old != new:
            identity_changes[field] = {"before": old, "after": new}
    decision_changes = {}
    for field in ("missing_evidence", "suggested_actions", "requires_human_review"):
        old = (before.get("decision") or {}).get(field)
        new = (after.get("decision") or {}).get(field)
        if old != new:
            decision_changes[field] = {"before": old, "after": new}
    version_changes = {}
    for field in ("identity_resolver_version", "adaptive_recovery_policy_version",
                  "reference_catalog_versions", "source_coverage", "source_revisions"):
        old, new = before_replay.get(field), after_replay.get(field)
        if old != new:
            version_changes[field] = {"before": old, "after": new}
    causes = []
    if added:
        causes.append("new_observation")
    if removed:
        causes.append("removed_hypothetical_observation")
    if any(left[key].get("quality") != right[key].get("quality") for key in changed):
        causes.append("changed_evidence_quality")
    if any(left[key].get("source_revision") != right[key].get("source_revision") for key in changed):
        causes.append("changed_source_revision")
    if before.get("policy_version") != after.get("policy_version"):
        causes.append("changed_policy")
    if "reference_catalog_versions" in version_changes:
        causes.append("changed_reference_data")
    if "source_coverage" in version_changes:
        causes.append("changed_source_coverage")
    if "source_revisions" in version_changes:
        causes.append("changed_source_revision")
    if "identity_resolver_version" in version_changes:
        causes.append("changed_resolver_behavior")
    if (assessment_changes or finding_changes or identity_changes or decision_changes) and not causes:
        causes.append("unknown_cause")
    attribution = "combined_changes" if len(set(causes) - {"unknown_cause"}) > 1 else (
        "single_changed_input" if causes and causes != ["unknown_cause"] else "unknown")
    return {"before_run_id": before.get("id"), "after_run_id": after.get("id"),
            "added_evidence_ids": added, "removed_evidence_ids": removed, "changed_evidence_ids": changed,
            "assessment_changes": assessment_changes, "finding_changes": finding_changes,
            "identity_changes": identity_changes, "decision_changes": decision_changes,
            "version_changes": version_changes,
            "causes_supported_by_inputs": causes,
            "attribution": attribution,
            "limitations": ["Cause labels identify changed inputs; they do not prove causal sufficiency."]}
