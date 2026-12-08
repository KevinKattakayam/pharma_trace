"""Drug verification router: barcode/QR, image, batch, offline sync.

Fixes audit findings P1, P3, P4, S2, S6, S14, S15, S16 and integrates Pack Check, regulator
batch alerts and the LASA guard. Safety invariants (tests/test_verify_router.py):

* Only an authoritative serial response can yield ``authentic`` / ``counterfeit``.
* An active recall from ANY source is never hidden by another source being unavailable.
* Unknown recall status is reported as ``inconclusive`` and never as clear.
* Every response carries ``requires_human_review=True`` unless serial-verified.
* A failed audit write is reported (``audit_status="failed"``), never faked.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.requests import Request

from config import get_settings
from dependencies import get_current_user, require_current_user
from models.exceptions import DatabaseReadError, DatabaseWriteError
from models.schemas import (
    AssessmentState,
    BarcodeVerifyRequest,
    BatchAuditRequest,
    BatchVerifyRequest,
    CurrentUser,
    EvidenceContinuationRequest,
    EvidenceItem,
    ImageVerifyRequest,
    InteractionsPhotoRequest,
    OfflineSyncRequest,
    SymptomSafetyRequest,
    VerificationAssessment,
    VerificationResponse,
)
from repositories.entities import VerificationRepository
from services import gs1, tasks
from services.adaptive_recovery import plan_recovery
from services.assessment_mapping import AssessmentInputs, derive_assessment
from services.audit import try_add_audit_record
from services.cdsco import check_cdsco_recall, lookup_indian_drug
from services.cold_chain import check_cold_chain
from services.confidence import SUSPICION_CODES, assess_verdict, compute_confidence
from services.drug_resolver import resolve_drug_name
from services.evidence_engine import Observation, SourceClass, evaluate
from services.evidence_store import read_child, read_run, save_run
from services.gtin import parse_cdsco_barcode, validate_gtin
from services.interactions import check_all_interactions
from services.limiter import limiter
from services.manufacturer_verification import verify_serialized_package
from services.multimodal import assess_image, extract_printed_fields
from services.openfda import check_drug_shortage, check_recalls, extract_openfda_info, get_drug_label, lookup_by_ndc
from services.pharma_identity import resolve_observed
from services.reference_catalog import retrieve_candidates
from services.side_effects import extract_side_effects_from_label
from services.vision import analyze_multiple_pills_image, analyze_pill_image

logger = structlog.get_logger()
router = APIRouter(prefix="/verify", tags=["verification"])
verification_repo = VerificationRepository()

PRIVILEGED_ROLES = ("admin", "regulator", "auditor")
APPROXIMATE_SOURCES = {"rxnorm_suggest", "cdsco_fuzzy", "drugbank_fuzzy", "vernacular_fuzzy", "llm"}
ANON_BATCH_LIMIT = 10


# ─────────────────────────────── pure helpers ───────────────────────────────
def merge_recall_status(fda_result: Any, cdsco_result: Any) -> tuple[str, list[dict[str, Any]]]:
    """Combine recall sources. Returns (status, active_recalls).

    status: ``active`` if any reachable source reports a recall (even if another source is
    down); ``none_found`` only if every source answered and none reported one; otherwise
    ``inconclusive``.
    """
    fda_ok = isinstance(fda_result, list) and not any(isinstance(r, dict) and r.get("error") for r in fda_result)
    fda_active = [r for r in fda_result if isinstance(r, dict) and not r.get("error")] if isinstance(fda_result, list) else []
    cdsco_ok = isinstance(cdsco_result, dict) and bool(cdsco_result.get("available"))
    recalls = list(fda_active)
    if isinstance(cdsco_result, dict) and cdsco_result.get("has_cdsco_recall"):
        recalls.append({
            "source": "CDSCO",
            "status": "Ongoing",
            "reason_for_recall": cdsco_result.get("recall_reason", "CDSCO safety alert"),
            "report_date": cdsco_result.get("recall_date"),
        })
    if recalls:
        return "active", recalls
    if fda_ok and cdsco_ok:
        return "none_found", []
    return "inconclusive", []


def _no_active_recall(status: str) -> bool | None:
    return {"active": False, "none_found": True}.get(status)


def _evidence_dump(evidence: list[EvidenceItem]) -> list[dict[str, Any]]:
    return [e.model_dump() for e in evidence]


def _verification_assessment(*, identity: AssessmentState, record: AssessmentState,
                             packaging: AssessmentState, regulatory: AssessmentState,
                             serial: AssessmentState, reasons: list[str]) -> VerificationAssessment:
    """Compatibility helper for callers constructing an already classified assessment."""
    return VerificationAssessment(identity=identity, record_existence=record,
        packaging_consistency=packaging, regulatory_alert=regulatory,
        serialized_identifier=serial, reason_codes=list(dict.fromkeys(reasons)),
        requires_human_review=True)


def _looks_like_gtin(code: str) -> bool:
    return code.isdigit() and len(code) in (8, 12, 13, 14)


def _is_gs1(code: str) -> bool:
    c = code.strip()
    return c.startswith(("(01)", "]d2", "]C1", "]Q3")) or "/01/" in c or (c.startswith("01") and len(c) > 16 and not c.isdigit())


async def _audit(verification_id: str, data: dict[str, Any], user: CurrentUser | None, evidence: list[EvidenceItem] | None = None) -> tuple[str | None, str]:
    record = await try_add_audit_record(verification_id, {
        **data,
        "actor": user.user_id if user else None,
        "actor_role": user.role if user else "anonymous",
        "clinic_id": user.clinic_id if user else None,
    })
    if record is None:
        if evidence is not None:
            evidence.append(EvidenceItem(check="audit_trail", status="warn", description="This result could not be written to the audit trail. Treat it as unrecorded.", weight=0.0))
        return None, "failed"
    return record["audit_hash"], "recorded"


async def _persist(row: dict[str, Any]) -> None:
    try:
        await verification_repo.create(row)
    except Exception as exc:  # noqa: BLE001 - persistence is best-effort; audit is the record of truth
        logger.error("verification_persist_failed", verification_id=row.get("id"), error=repr(exc))


# ─────────────────────────────── barcode core ───────────────────────────────
async def verify_barcode_core(body: BarcodeVerifyRequest, user: CurrentUser | None) -> VerificationResponse:
    settings = get_settings()
    barcode = body.barcode.strip()
    if not barcode:
        raise HTTPException(status_code=400, detail="Barcode is required")
    flags: list[str] = []
    evidence_extra: list[EvidenceItem] = []

    # 1. Parse: India GSR 823(E) QR → GS1 → plain GTIN/NDC/name
    qr = parse_cdsco_barcode(barcode)
    gs1_data: dict[str, Any] = {}
    gtin_result: dict[str, Any] = {}
    if qr["valid"]:
        lookup_key = qr["gtin"] or qr["brand_name"] or qr["generic_name"] or barcode
        batch_no = qr["batch_no"]
    elif _is_gs1(barcode):
        gs1_data = gs1.parse(barcode)
        lookup_key = gs1_data.get("gtin") or barcode
        batch_no = gs1_data.get("lot")
        if gs1_data.get("gtin_check_digit_valid") is False:
            flags.append("invalid_check_digit")
    else:
        gtin_result = validate_gtin(barcode)
        lookup_key = gtin_result.get("ndc_extracted") or barcode
        batch_no = None
        if _looks_like_gtin(barcode) and not gs1.gtin_check_digit_ok(barcode):
            flags.append("invalid_check_digit")
    barcode_valid = bool(qr["valid"] or gs1_data.get("valid") or gtin_result.get("valid"))
    captured_batch = batch_no
    if body.printed and body.printed.batch_no and not batch_no:
        batch_no = body.printed.batch_no

    # 2. Registry lookups (OpenFDA → CDSCO → resolver)
    ndc_result = await lookup_by_ndc(lookup_key, api_key=settings.openfda_api_key, report_miss=True)
    ndc_search_completed = isinstance(ndc_result, dict) and ndc_result.get("lookup_status") == "not_found"
    if isinstance(ndc_result, dict) and (ndc_result.get("error") or ndc_search_completed):
        ndc_result = None
    cdsco_drug = resolved = None
    if not ndc_result:
        cdsco_drug = await lookup_indian_drug(lookup_key)
        if not cdsco_drug and " " in lookup_key and len(first := lookup_key.split()[0]) >= 4:
            cdsco_drug = await lookup_indian_drug(first)
        if not cdsco_drug:
            raw = await resolve_drug_name(lookup_key)
            if raw and raw.get("source") != "unresolved":
                resolved = raw
    registry_match = bool(ndc_result or cdsco_drug or resolved)
    approximate = bool(resolved and (resolved.get("source") in APPROXIMATE_SOURCES or float(resolved.get("confidence", 0)) < 0.95))

    if ndc_result:
        drug_info = extract_openfda_info(ndc_result)
    elif cdsco_drug:
        drug_info = {
            "brand_name": cdsco_drug.get("brand_name"), "generic_name": cdsco_drug.get("generic_name"),
            "manufacturer": cdsco_drug.get("manufacturer"), "ndc": cdsco_drug.get("ndc"),
            "product_type": None, "route": cdsco_drug.get("route"),
            "active_ingredients": cdsco_drug.get("generic_name"), "substance_name": cdsco_drug.get("generic_name"),
        }
    elif resolved:
        drug_info = {
            "brand_name": resolved.get("brand_name") or lookup_key, "generic_name": resolved.get("generic_name"),
            "manufacturer": resolved.get("manufacturer"), "ndc": str(resolved.get("rxcui") or "") or None,
            "product_type": None, "route": None,
            "active_ingredients": resolved.get("generic_name"), "substance_name": resolved.get("generic_name"),
        }
    else:
        drug_info = {
            "brand_name": qr.get("brand_name"), "generic_name": qr.get("generic_name"), "manufacturer": qr.get("manufacturer"),
            "ndc": None, "product_type": None, "route": None, "active_ingredients": None, "substance_name": qr.get("generic_name"),
        }
    # A registry miss is negative evidence only where the consulted registry is authoritative
    # for that code type: US NDC / NDC-bearing UPC-A (prefix 3) vs openFDA. For Indian and
    # other GTINs our registries have large coverage gaps, so a miss is "unknown", not suspicious.
    digits = barcode.replace("-", "")
    ndc_like = gtin_result.get("format") == "NDC" or (digits.isdigit() and (len(digits) in (10, 11) or (len(digits) == 12 and digits.startswith("3"))))
    captured_identity = body.printed.model_dump(exclude_none=True) if body.printed else {}
    for field in ("brand_name", "generic_name", "manufacturer"):
        if qr.get(field) and not captured_identity.get(field):
            captured_identity[field] = qr[field]
    if ndc_like and ndc_result:
        captured_identity["identifier"] = lookup_key
    catalog_candidates = await retrieve_candidates(
        identifier=str(captured_identity.get("identifier") or ""),
        name=str(captured_identity.get("brand_name") or ""),
        ingredient=str(captured_identity.get("generic_name") or ""),
    )
    identity_resolution = resolve_observed(captured_identity, ndc_result or cdsco_drug, catalog=catalog_candidates)
    registry_match_flag: bool | None = True if registry_match else (False if ndc_like and ndc_search_completed else None)
    if not registry_match and not ndc_like:
        evidence_extra.append(EvidenceItem(check="registry_coverage", status="warn", description="Not found in the consulted registries. Their coverage of this code type is incomplete, so this is not evidence either way.", weight=0.0))
    brand = drug_info.get("brand_name") or ""
    generic = drug_info.get("substance_name") or drug_info.get("generic_name") or ""

    # 3. Recalls (FDA + CDSCO) and shortage, in parallel
    async def _no_shortage() -> dict[str, Any]:
        return {"in_shortage": False}

    fda_res, cdsco_res, shortage = await asyncio.gather(
        check_recalls(ndc=drug_info.get("ndc"), drug_name=brand or generic, api_key=settings.openfda_api_key),
        check_cdsco_recall(drug_name=brand or generic, batch_no=batch_no),
        check_drug_shortage(generic, api_key=settings.openfda_api_key) if generic else _no_shortage(),
        return_exceptions=True,
    )
    recall_status, _recalls = merge_recall_status(fda_res, cdsco_res)

    # 4. Regulator batch alerts + pack consistency (feature-flagged)
    batch_alerts = pack = price_result = None
    if settings.feature_batch_alerts:
        from services.batch_alerts import get_index
        batch_alerts = get_index().match(batch_no, brand, generic, drug_info.get("manufacturer"),
                                         captured_identity.get("strength"), captured_identity.get("dosage_form"))
        if identity_resolution["status"] == "resolved" and not batch_alerts.get("coverage", {}).get("is_sample_data", True):
            flags.extend(batch_alerts["integrity_flags"])
    if settings.feature_pack_check and (qr["valid"] or gs1_data.get("gtin") or body.printed):
        from services.pack_check import check_pack
        pack = check_pack(qr_payload=barcode if (qr["valid"] or gs1_data) else None,
                          printed=body.printed.model_dump() if body.printed else None,
                          units_in_pack=body.units_in_pack)
        price_result = pack.get("price_check")
        flags.extend(f for f in pack["integrity_flags"] if f != "batch_alert")

    # 5. Label, side effects, cold chain
    label = await get_drug_label(ndc=drug_info.get("ndc"), drug_name=brand or generic or None, api_key=settings.openfda_api_key)
    side_effects = await extract_side_effects_from_label(label, brand or generic or lookup_key) if label else []
    cold: dict[str, Any] = {}
    cold_chain_ok = None
    if body.location:
        cold = await check_cold_chain(body.location.lat, body.location.lng, label=label)
        if cold.get("available"):
            cold_chain_ok = cold.get("ok", True)

    confidence, evidence = compute_confidence(
        barcode_valid=barcode_valid, openfda_match=registry_match, recall_status=_no_active_recall(recall_status),
        image_match=None, cold_chain_ok=cold_chain_ok,
    )
    evidence.extend(evidence_extra)

    # 6. Authoritative serial verification (only source of authentic/counterfeit)
    serial = await verify_serialized_package(
        gtin=gs1_data.get("gtin") or qr.get("gtin"), serial_number=gs1_data.get("serial_number"), lot=batch_no,
    )
    if serial.get("verified") is True:
        confidence = 100.0
        evidence.append(EvidenceItem(check="authoritative_serial", status="pass", description="Package serial confirmed by the authorised verification service.", weight=100.0))
    elif serial.get("verified") is False:
        evidence.append(EvidenceItem(check="authoritative_serial", status="fail", description="Package serial REJECTED by the authorised verification service. Do not use or dispense; escalate.", weight=100.0))
    else:
        evidence.append(EvidenceItem(check="authoritative_serial", status="warn", description="No authoritative serial check was available. This is a record match only, not proof of authenticity.", weight=0.0))
    if recall_status == "inconclusive":
        evidence.append(EvidenceItem(check="recall_coverage", status="warn", description="One or more recall sources were unavailable, so recall status is inconclusive.", weight=0.0))
    if approximate:
        evidence.append(EvidenceItem(check="name_match", status="warn", description=f"The name was matched approximately to '{brand or generic}'. Confirm the exact name on the pack.", weight=0.0))
    for code in dict.fromkeys(flags):
        evidence.append(EvidenceItem(check=code, status="fail", description=SUSPICION_CODES.get(code, code), weight=0.0))

    verdict, reasons = assess_verdict(
        serial_verification=serial.get("verified"), no_active_recall=_no_active_recall(recall_status),
        registry_match=registry_match_flag, integrity_flags=flags, confidence=confidence,
    )

    lasa = None
    if settings.feature_lasa_guard and (brand or generic):
        from services.lasa import check_name
        lasa = check_name(brand or generic, generic or None)

    # 7. Audit + persist
    verification_id = str(uuid.uuid4())
    audit_hash, audit_status = await _audit(verification_id, {
        "event_type": "verification", "method": "barcode", "verdict": verdict, "confidence": confidence,
        "drug": brand or generic or None, "barcode": barcode, "batch_number": batch_no, "source": body.source,
        "client_reported_at": body.verified_at, "verification_scope": "authoritative_serial" if serial.get("verified") is not None else "record_match_only",
        "evidence": _evidence_dump(evidence), "reasons": reasons, "recall_status": recall_status,
    }, user, evidence)
    await _persist({
        "id": verification_id, "barcode": barcode, "method": "barcode", "verdict": verdict, "confidence": confidence,
        "brand_name": brand or None, "generic_name": drug_info.get("generic_name"), "manufacturer": drug_info.get("manufacturer"),
        "ndc": drug_info.get("ndc"), "has_recall": recall_status != "none_found", "evidence": _evidence_dump(evidence),
        "audit_hash": audit_hash, "gtin_data": gtin_result or gs1_data or None,
        "temperature_c": cold.get("temperature_c"), "humidity_pct": cold.get("humidity_pct"),
        "location": body.location.wkt() if body.location else None,
        "clinic_id": user.clinic_id if user else None, "user_id": user.user_id if user else None,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })

    if settings.feature_passive_alias_learning and user and drug_info.get("generic_name") and not approximate:
        from services.vernacular_resolver import learn_from_verification
        tasks.spawn(learn_from_verification(
            query=barcode, brand_name=brand, generic_name=drug_info["generic_name"],
            active_ingredients=[drug_info["generic_name"]],
        ), name="alias_learning")

    observations: list[Observation] = []
    def observe(claim: str, value: str, source: SourceClass, source_id: str, *, reviewed: bool = False,
                normalized: str | None = None, source_revision: str | None = None) -> None:
        observations.append(Observation(evidence_id=f"{verification_id}:{len(observations)}", run_id=verification_id,
            subject="medicine_package", claim_type=claim, original_value=value[:2048], normalized_value=(normalized or value)[:2048],
            source_class=source, source_id=source_id, source_revision=source_revision,
            review_status="reviewed" if reviewed else "unreviewed"))

    if gs1_data.get("gtin"):
        observe("gtin", gs1_data["gtin"], SourceClass.package, "gs1_capture")
    if "invalid_check_digit" in flags:
        observe("gtin_check_digit", "invalid", SourceClass.package, "barcode_parser", reviewed=True)
    if brand or generic:
        observe("identity", brand or generic, SourceClass.registry if registry_match else SourceClass.package,
                "consulted_registry" if registry_match else "package_capture", reviewed=registry_match and not approximate)
    if captured_batch:
        observe("batch", captured_batch, SourceClass.package, "code_capture")
    from services.pack_check import parse_label_date
    compared_fields = []
    for field, claim, encoded in (
        ("expiry_date", "expiry", gs1_data.get("expiry_date") or qr.get("expiry_date")),
        ("mfg_date", "manufactured", gs1_data.get("production_date") or qr.get("mfg_date")),
    ):
        printed = getattr(body.printed, field, None)
        for value, source, source_id in (
            (encoded, SourceClass.package, "code_capture"), (printed, SourceClass.user, "printed_label"),
        ):
            parsed = parse_label_date(value, end_of_month=claim == "expiry")
            if parsed:
                observe(claim, str(value), source, source_id, normalized=parsed.isoformat())
        if parse_label_date(encoded, end_of_month=False) and parse_label_date(printed, end_of_month=False):
            compared_fields.append(field)
    if body.printed:
        if body.printed.batch_no:
            observe("batch", body.printed.batch_no, SourceClass.user, "printed_label")
        if captured_batch and body.printed.batch_no:
            compared_fields.append("batch_no")
    if isinstance(serial.get("verified"), bool):
        observe("serial_status", "verified_issued" if serial["verified"] else "rejected", SourceClass.manufacturer, "configured_identifier_authority", reviewed=True)
    confirmed_alert = next((match for match in batch_alerts.get("matches", []) if
        match.get("eligible") is True
        and str(match.get("product_name", "")).strip().casefold() in {brand.casefold(), generic.casefold()} - {""}
        ), None) if batch_alerts and identity_resolution["status"] == "resolved" and not approximate else None
    exact_alert = confirmed_alert is not None
    if exact_alert:
        observe("regulator_alert", "exact_product_batch_match", SourceClass.regulator,
                str(confirmed_alert.get("source") or "official_alert"), reviewed=True,
                source_revision=confirmed_alert["source_revision"])
    required_fields: tuple[str, ...] = ()
    if settings.regulatory_policy_path and cdsco_drug and cdsco_drug.get("regulatory_category"):
        try:
            from pathlib import Path

            from services.regulatory_policy import load_policies, select_policy
            policy_state, policy = select_policy(load_policies(Path(settings.regulatory_policy_path)),
                jurisdiction="IN", category=cdsco_drug["regulatory_category"], on_date=datetime.now(timezone.utc).date())
            if policy_state == "applicable" and policy:
                required_fields = policy.required_fields
                for field in required_fields:
                    observe("policy_requirement", field, SourceClass.regulator, policy.identifier,
                            reviewed=True, source_revision=policy.source_revision)
        except (OSError, ValueError, KeyError) as exc:
            logger.warning("regulatory_policy_unavailable", error_type=type(exc).__name__)
    decision_model = evaluate(observations, required_fields=required_fields)
    decision = decision_model.model_dump(mode="json")
    assessment_inputs = AssessmentInputs(
        identity_status=identity_resolution["status"],
        registry_record_found=bool(ndc_result or cdsco_drug),
        registry_search_completed=bool(ndc_like and ndc_search_completed),
        packaging_conflict=bool(pack and "label_inconsistent" in pack.get("integrity_flags", [])),
        packaging_consistent=bool(pack and compared_fields and pack.get("status") == "consistent"),
        regulator_matched=recall_status == "active" or exact_alert,
        serial_status="verified_issued" if serial.get("verified") is True else "rejected" if serial.get("verified") is False else "authority_unavailable" if gs1_data.get("serial_number") else "not_checked",
        reason_codes=reasons)
    assessment = derive_assessment(assessment_inputs)
    recovery = plan_recovery(identity=identity_resolution, observations=observations,
                             decision=decision_model,
                             regulatory_available=assessment.regulatory_alert != AssessmentState.unavailable,
                             serial_available=assessment.serialized_identifier != AssessmentState.authority_unavailable)
    try:
        await save_run(verification_id, observations, decision_model, assessment,
                       user_id=user.user_id if user else None, clinic_id=user.clinic_id if user else None,
                       created_at=datetime.now(timezone.utc).isoformat(),
                       required_fields=required_fields,
                       context={"identity_resolution": identity_resolution,
                                "identity_input": captured_identity,
                                "assessment_inputs": assessment_inputs.model_dump(mode="json"),
                                "source_coverage": (batch_alerts or {}).get("coverage", "unknown")})
        evidence_persistence = "recorded"
    except (DatabaseReadError, DatabaseWriteError, sqlite3.Error, ValueError) as exc:
        logger.error("evidence_persist_failed", verification_id=verification_id, error_type=type(exc).__name__)
        evidence_persistence = "failed"

    return VerificationResponse(
        verification_id=verification_id, verdict=verdict, confidence=confidence,
        assessment=assessment,
        identity_resolution=identity_resolution,
        evidence_decision=decision,
        evidence_persistence=evidence_persistence,
        evidence_reference=verification_id if user and evidence_persistence == "recorded" else None,
        recovery_plan=recovery.model_dump(mode="json"),
        brand_name=drug_info.get("brand_name"), generic_name=drug_info.get("generic_name"),
        manufacturer=drug_info.get("manufacturer"), ndc=drug_info.get("ndc"), product_type=drug_info.get("product_type"),
        route=drug_info.get("route"), active_ingredients=drug_info.get("active_ingredients"),
        has_recall=recall_status != "none_found", recall_status=recall_status,
        evidence=evidence, side_effects=side_effects, audit_hash=audit_hash, audit_status=audit_status,
        shortage=shortage if isinstance(shortage, dict) else {"in_shortage": False},
        requires_human_review=serial.get("verified") is not True,
        verification_scope="authoritative_serial" if serial.get("verified") is not None else "record_match_only",
        data_freshness={"external_data_max_age_hours": settings.external_data_max_age_hours, "authoritative_serial_available": serial.get("available", False)},
        verdict_reasons=reasons, pack_check=pack, batch_alerts=batch_alerts, lasa=lasa, price_check=price_result,
        name_match_approximate=approximate,
    )


@router.post("/barcode", response_model=VerificationResponse)
@limiter.limit("30/minute")
async def verify_barcode(request: Request, body: BarcodeVerifyRequest, user: CurrentUser | None = Depends(get_current_user)):
    """Verify by barcode, GS1 DataMatrix, India GSR 823(E) QR, NDC or name."""
    return await verify_barcode_core(body, user)


@router.get("/evidence/{verification_id}")
async def get_verification_evidence(verification_id: str, user: CurrentUser = Depends(require_current_user)):
    if not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", verification_id):
        raise HTTPException(status_code=400, detail="Invalid verification reference")
    try:
        row = await read_run(verification_id, user_id=user.user_id, clinic_id=user.clinic_id)
    except (DatabaseReadError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Evidence storage unavailable") from None
    if row is None:
        raise HTTPException(status_code=404, detail="Evidence run not found")
    return row


@router.post("/evidence/{verification_id}/continue")
@limiter.limit("10/minute")
async def continue_evidence(request: Request, verification_id: str, body: EvidenceContinuationRequest,
                            user: CurrentUser = Depends(require_current_user)):
    """Create a new owned run from a targeted image; preserve the prior decision."""
    if not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", verification_id):
        raise HTTPException(status_code=400, detail="Invalid verification reference")
    try:
        parent = await read_run(verification_id, user_id=user.user_id, clinic_id=user.clinic_id)
    except (DatabaseReadError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Evidence storage unavailable") from None
    if parent is None:
        raise HTTPException(status_code=404, detail="Evidence run not found")
    try:
        created = datetime.fromisoformat(parent["created_at"])
        if created.tzinfo is None or (datetime.now(timezone.utc) - created).total_seconds() > 7 * 86400:
            raise ValueError("expired")
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=409, detail="Verification session expired or has unknown age") from None
    quality = assess_image(body.image)
    if quality.state == "insufficient_visual_evidence":
        raise HTTPException(status_code=422, detail="Image could not be decoded safely")
    if body.action_id and body.action_id not in {
        "capture_strength_panel", "capture_ingredient_panel", "capture_formulation_panel",
        "capture_manufacturer_panel", "capture_batch_expiry_region", "retake_relevant_region"}:
        raise HTTPException(status_code=422, detail="Unknown acquisition action")
    try:
        uuid.UUID(body.operation_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid operation identifier") from None
    # The content hash, rather than a caller-chosen key, prevents duplicate
    # sibling decisions when the same photograph is submitted with a new key.
    new_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"pharmatrace:{verification_id}:{user.user_id}:{quality.artifact_hash}"))
    fingerprint = hashlib.sha256(f"{verification_id}|{quality.artifact_hash}|{body.extracted_text or ''}|{body.action_id or ''}".encode()).hexdigest()
    try:
        existing = await read_run(new_id, user_id=user.user_id, clinic_id=user.clinic_id)
    except (DatabaseReadError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Evidence storage unavailable") from None
    if existing:
        if existing.get("input_fingerprint") != fingerprint:
            raise HTTPException(status_code=409, detail="Conflicting acquisition retry")
        return existing
    try:
        if await read_child(verification_id, user_id=user.user_id, clinic_id=user.clinic_id):
            raise HTTPException(status_code=409, detail="This decision already has a continuation; continue its latest revision")
    except (DatabaseReadError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Evidence storage unavailable") from None
    prior = [Observation.model_validate(item) for item in parent["observations"]]
    if any(not finding.get("possible") and finding.get("severity") in {"high", "critical"}
           for finding in parent.get("decision", {}).get("findings", [])):
        raise HTTPException(status_code=409, detail="Reliable contradiction requires human review")
    if any(item.artifact_hash == quality.artifact_hash for item in prior):
        raise HTTPException(status_code=409, detail="Image already acquired for this verification")
    if len(prior) >= 96:
        raise HTTPException(status_code=409, detail="Evidence limit reached; request human review")
    depth = 0
    ancestor = parent
    while ancestor.get("parent_run_id"):
        depth += 1
        if depth >= 3:
            raise HTTPException(status_code=409, detail="Acquisition budget exhausted")
        try:
            ancestor = await read_run(ancestor["parent_run_id"], user_id=user.user_id, clinic_id=user.clinic_id)
        except (DatabaseReadError, sqlite3.Error):
            raise HTTPException(status_code=503, detail="Evidence storage unavailable") from None
        if ancestor is None:
            raise HTTPException(status_code=409, detail="Decision ancestry unavailable")
    attempts = dict(parent.get("attempts") or {})
    if body.action_id:
        if attempts.get(body.action_id, 0) >= 2:
            raise HTTPException(status_code=409, detail="This evidence request has already been attempted twice")
        attempts[body.action_id] = attempts.get(body.action_id, 0) + 1
    inherited = [item.model_copy(update={"run_id": new_id}) for item in prior]
    inherited.append(Observation(evidence_id=f"{new_id}:image", run_id=new_id,
        subject="medicine_package", claim_type="image_artifact", original_value=quality.artifact_hash,
        normalized_value=quality.artifact_hash, source_class=SourceClass.user,
        source_id="uploaded_image", artifact_hash=quality.artifact_hash,
        acquired_at=datetime.now(timezone.utc).isoformat(),
        extraction_method="content_hash", quality=quality.state))
    inherited.extend(extract_printed_fields(new_id, body.extracted_text,
        image_hash=quality.artifact_hash, start=0,
        quality="image_warning" if quality.findings else "unreviewed"))
    decision = evaluate(inherited)
    captured = {}
    for item in inherited:
        if item.quality in {"unreadable", "image_warning"}:
            continue
        if item.claim_type == "identity":
            captured["brand_name"] = item.normalized_value
        elif item.claim_type in {"strength", "manufacturer"}:
            captured[item.claim_type] = item.normalized_value
    catalog = await retrieve_candidates(name=str(captured.get("brand_name") or ""))
    identity = resolve_observed(captured, None, catalog=catalog)
    trusted_identity = any(item.claim_type in {"identity", "identifier"} and
        item.source_class in {SourceClass.registry, SourceClass.package, SourceClass.manufacturer} for item in inherited)
    if identity["status"] == "resolved" and not trusted_identity:
        identity = {**identity, "status": "ambiguous", "reason": "Client-supplied text requires independent identity confirmation"}
    previous = VerificationAssessment.model_validate(parent["assessment"])
    contradiction = any(f.rule_id in {"conflicting_batch", "conflicting_expiry", "strength_mismatch", "form_mismatch", "manufacturer_mismatch"}
                        for f in decision.findings)
    continuation_inputs = AssessmentInputs(
        identity_status=identity["status"],
        registry_record_found=previous.record_existence == AssessmentState.confirmed,
        registry_search_completed=previous.record_existence == AssessmentState.not_found,
        packaging_conflict=contradiction,
        regulator_matched=previous.regulatory_alert == AssessmentState.matched,
        serial_status=previous.serialized_identifier.value,
        reason_codes=previous.reason_codes)
    assessment = derive_assessment(continuation_inputs)
    recovery = plan_recovery(identity=identity, observations=inherited, decision=decision,
        quality=quality, regulatory_available=assessment.regulatory_alert != AssessmentState.unavailable,
        serial_available=assessment.serialized_identifier != AssessmentState.authority_unavailable,
        attempts=attempts, budget=3 - depth)
    try:
        return await save_run(new_id, inherited, decision, assessment,
            user_id=user.user_id, clinic_id=user.clinic_id, parent_run_id=verification_id,
            input_fingerprint=fingerprint, attempts=attempts,
            context={"operation_id": body.operation_id, "image_quality": quality.model_dump(mode="json"),
                     "identity_resolution": identity, "identity_input": captured,
                     "assessment_inputs": continuation_inputs.model_dump(mode="json"),
                     "source_coverage": (parent.get("context") or {}).get("replay", {}).get("source_coverage", "unknown"),
                     "recovery_plan": recovery.model_dump(mode="json")},
            created_at=datetime.now(timezone.utc).isoformat())
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (DatabaseWriteError, sqlite3.IntegrityError):
        try:
            if await read_child(verification_id, user_id=user.user_id, clinic_id=user.clinic_id):
                raise HTTPException(status_code=409, detail="This decision already has a continuation")
        except (DatabaseReadError, sqlite3.Error):
            pass
        raise HTTPException(status_code=503, detail="Evidence could not be persisted") from None
    except (DatabaseReadError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Evidence could not be persisted") from None


# ─────────────────────────────── image ───────────────────────────────
@router.post("/image", response_model=VerificationResponse)
@limiter.limit("10/minute")
async def verify_image(request: Request, body: ImageVerifyRequest, user: CurrentUser | None = Depends(get_current_user)):
    """Identify from a pack/pill photo (OCR + optional vision AI). Always requires review."""
    settings = get_settings()
    quality = assess_image(body.image)
    if quality.state == "insufficient_visual_evidence":
        raise HTTPException(status_code=422, detail="Image could not be decoded safely")
    # Explicit opt-in is required before transmitting a photograph to the
    # existing remote vision provider. Local client text still remains unreviewed.
    vision = await analyze_pill_image(body.image, body.extracted_text) if body.allow_external_vision else {
        "available": False, "reason": "External vision was not requested", "analysis": None}
    analysed = bool(vision.get("available"))
    analysis = vision.get("analysis", {}) if analysed else {}
    source_method = vision.get("source_method", "OCR")
    preliminary = extract_printed_fields("preliminary", body.extracted_text,
        image_hash=quality.artifact_hash)
    labeled_name = next((item.normalized_value for item in preliminary if item.claim_type == "brand_name"), None)
    short_name = (body.extracted_text or "").strip()
    if not re.fullmatch(r"[\w][\w -]{1,79}", short_name) or len(short_name.split()) > 4:
        short_name = ""
    captured_name = labeled_name or analysis.get("possible_drug") or short_name or None
    flags: list[str] = []

    expiry_info = None
    if body.extracted_text:
        from services.expiry import extract_expiry_date
        expiry_info = extract_expiry_date(body.extracted_text)
        if expiry_info and expiry_info.get("status") == "expired":
            flags.append("expired")

    suspicion = str(analysis.get("SUSPICION_LEVEL", analysis.get("suspicion_level", ""))).lower()
    if suspicion == "high":
        flags.append("vision_high_suspicion")

    query = captured_name
    registry_match: bool | None = None
    info: dict[str, Any] = {}
    approximate = False
    if query:
        registry_match = False
        ndc = await lookup_by_ndc(query, api_key=settings.openfda_api_key)
        if ndc and not ndc.get("error"):
            info, registry_match = extract_openfda_info(ndc), True
        if not registry_match:
            cd = await lookup_indian_drug(query)
            if not cd and " " in query and len(first := query.split()[0]) >= 4:
                cd = await lookup_indian_drug(first)
            if cd:
                info, registry_match = cd, True
        if not registry_match:
            raw = await resolve_drug_name(query)
            if raw and raw.get("source") != "unresolved":
                info = {"brand_name": raw.get("brand_name") or query, "generic_name": raw.get("generic_name"), "manufacturer": raw.get("manufacturer")}
                registry_match, approximate = True, True

    cold: dict[str, Any] = {}
    cold_ok = None
    if body.location:
        cold = await check_cold_chain(body.location.lat, body.location.lng)
        if cold.get("available"):
            cold_ok = cold.get("ok", True)

    confidence, evidence = compute_confidence(barcode_valid=False, openfda_match=bool(registry_match), recall_status=None, cold_chain_ok=cold_ok)
    evidence.append(EvidenceItem(
        check="vision_analysis", status="warn",
        description=(f"{source_method} (AI-generated, unverified): {analysis.get('REASONING', analysis.get('reasoning', 'analysis complete'))}"
                     if analysed else f"Vision analysis unavailable: {vision.get('reason', 'not configured')}"),
        weight=0.0,
    ))
    if approximate:
        evidence.append(EvidenceItem(check="name_match", status="warn", description="Name matched approximately; confirm the exact name on the pack.", weight=0.0))
    verdict, reasons = assess_verdict(integrity_flags=flags)
    brand = info.get("brand_name") or captured_name
    image_captured = {"brand_name": captured_name}
    image_catalog = await retrieve_candidates(name=str(image_captured["brand_name"] or ""))
    image_identity_resolution = resolve_observed(image_captured, info, catalog=image_catalog)

    lasa = None
    if settings.feature_lasa_guard and brand:
        from services.lasa import check_name
        lasa = check_name(str(brand)[:120], info.get("generic_name"))

    # Auto-save to the *caller's own* cabinet only (anonymous users are never pooled; audit S15).
    if user and expiry_info and expiry_info.get("status") != "unknown" and brand:
        try:
            from routers.cabinet import Medicine, add_medicine
            await add_medicine(Medicine(user_id=user.user_id, medicine_name=str(brand)[:200], expiry_date=expiry_info["raw_date"]), user)
        except Exception as exc:  # noqa: BLE001 - convenience feature must not fail verification
            logger.warning("cabinet_autosave_failed", error=repr(exc))

    verification_id = str(uuid.uuid4())
    audit_hash, audit_status = await _audit(verification_id, {
        "event_type": "verification", "method": "image", "verdict": verdict, "confidence": confidence,
        "drug": str(brand) if brand else None, "source": body.source, "client_reported_at": body.verified_at,
        "verification_scope": "image_or_record_match_only", "reasons": reasons, "vision_available": analysed,
        "external_vision_requested": body.allow_external_vision,
    }, user, evidence)
    await _persist({
        "id": verification_id, "method": "image", "verdict": verdict, "confidence": confidence, "brand_name": brand,
        "evidence": _evidence_dump(evidence), "audit_hash": audit_hash,
        "temperature_c": cold.get("temperature_c"), "humidity_pct": cold.get("humidity_pct"),
        "location": body.location.wkt() if body.location else None,
        "clinic_id": user.clinic_id if user else None, "user_id": user.user_id if user else None,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    image_assessment_inputs = AssessmentInputs(
        identity_status=image_identity_resolution["status"],
        registry_record_found=any(e.check in {"openfda_match", "cdsco_match", "drugbank_match"} and e.status == "pass" for e in evidence),
        reason_codes=reasons)
    image_assessment = derive_assessment(image_assessment_inputs)
    image_observations: list[Observation] = []
    image_observations.append(Observation(evidence_id=f"{verification_id}:image", run_id=verification_id,
        subject="medicine_package", claim_type="image_artifact", original_value=quality.artifact_hash,
        normalized_value=quality.artifact_hash, source_class=SourceClass.user,
        source_id="uploaded_image", artifact_hash=quality.artifact_hash,
        acquired_at=datetime.now(timezone.utc).isoformat(),
        extraction_method="content_hash", quality=quality.state))
    if brand:
        source = SourceClass.registry if registry_match and not approximate else SourceClass.user if body.extracted_text else SourceClass.ai
        image_observations.append(Observation(evidence_id=f"{verification_id}:0", run_id=verification_id,
            subject="medicine_package", claim_type="identity", original_value=str(brand)[:2048],
            normalized_value=str(brand)[:2048], source_class=source, source_id="image_verification"))
    image_observations.extend(extract_printed_fields(verification_id, body.extracted_text,
        image_hash=quality.artifact_hash, start=len(image_observations),
        quality="image_warning" if quality.findings else "unreviewed"))
    image_decision = evaluate(image_observations)
    recovery = plan_recovery(identity=image_identity_resolution, observations=image_observations,
                             decision=image_decision, quality=quality, regulatory_available=False)
    try:
        await save_run(verification_id, image_observations, image_decision, image_assessment,
                       user_id=user.user_id if user else None, clinic_id=user.clinic_id if user else None,
                       created_at=datetime.now(timezone.utc).isoformat(),
                       context={"identity_resolution": image_identity_resolution,
                                "identity_input": image_captured,
                                "assessment_inputs": image_assessment_inputs.model_dump(mode="json"),
                                "source_coverage": "unavailable",
                                "image_quality": quality.model_dump(mode="json")})
        evidence_persistence = "recorded"
    except (DatabaseReadError, DatabaseWriteError, sqlite3.Error, ValueError) as exc:
        logger.error("evidence_persist_failed", verification_id=verification_id, error_type=type(exc).__name__)
        evidence_persistence = "failed"
    return VerificationResponse(
        verification_id=verification_id, verdict=verdict, confidence=confidence, evidence=evidence,
        assessment=image_assessment, evidence_decision=image_decision.model_dump(mode="json"),
        identity_resolution=image_identity_resolution,
        evidence_persistence=evidence_persistence,
        evidence_reference=verification_id if user and evidence_persistence == "recorded" else None,
        image_quality=quality.model_dump(mode="json"), recovery_plan=recovery.model_dump(mode="json"),
        audit_hash=audit_hash, audit_status=audit_status, identification_source=source_method if analysed else "OCR registry match",
        brand_name=brand, generic_name=info.get("generic_name"), manufacturer=info.get("manufacturer"),
        product_type=info.get("product_type"), route=info.get("route"),
        active_ingredients=info.get("active_ingredients", info.get("generic_name")),
        expiry_info=expiry_info, ai_generated=analysed, requires_human_review=True,
        verification_scope="image_or_record_match_only", has_recall=True, recall_status="inconclusive",
        verdict_reasons=reasons, lasa=lasa, name_match_approximate=approximate,
    )


# ─────────────────────────────── AI helpers ───────────────────────────────
@router.post("/interactions-photo")
@limiter.limit("5/minute")
async def verify_interactions_photo(request: Request, body: InteractionsPhotoRequest, user: CurrentUser | None = Depends(get_current_user)):
    """Identify several strips in one photo, then run the interaction checker. AI output; review required."""
    vision = await analyze_multiple_pills_image(body.image)
    if not vision.get("available") or not vision.get("medications"):
        raise HTTPException(status_code=422, detail="Could not identify medicines in the image. " + str(vision.get("reason", "")))
    meds = vision["medications"]
    names = [n for m in meds if (n := m.get("generic_name") or m.get("brand_name"))]
    notice = "Medicine names were identified by AI from a photo and may be wrong. Confirm each name before relying on this check."
    if len(names) < 2:
        return {"identified_medicines": meds, "overall_risk": {"value": "unknown"}, "interactions": [],
                "message": "Fewer than two medicines identified.", "ai_generated": True, "safety_notice": notice}
    result = await check_all_interactions(names)
    return {"identified_medicines": meds, "overall_risk": result.get("overall_risk", {"value": "unknown"}),
            "interactions": result.get("interactions", []), "ai_generated": True,
            "clinical_review_required": True, "safety_notice": notice}


@router.post("/symptom-safety")
@limiter.limit("10/minute")
async def verify_symptom_safety(request: Request, body: SymptomSafetyRequest, user: CurrentUser | None = Depends(get_current_user)):
    """Cross-check OTC options against current medicines. Informational only; not a recommendation."""
    from services.symptom_graph import symptom_safety_app
    result = await symptom_safety_app.ainvoke({
        "symptoms": body.symptoms, "current_medications": body.current_medications, "suggested_otcs": [],
        "interactions_results": {}, "safe_options": [], "unsafe_options": [], "summary": "",
    })
    return {
        "suggested_otcs": result.get("suggested_otcs", []), "safe_options": result.get("safe_options", []),
        "unsafe_options": result.get("unsafe_options", []), "summary": result.get("summary", ""),
        "ai_generated": True, "not_medical_advice": True, "clinical_review_required": True,
        "safety_notice": "This is AI-generated general information, not a diagnosis or prescription. "
                         "Ask a pharmacist or doctor before taking any medicine, especially if symptoms are severe, "
                         "persistent, or you are pregnant, a child, elderly, or have other conditions.",
    }


# ─────────────────────────────── batch ───────────────────────────────
@router.post("/batch")
@limiter.limit("5/minute")
async def verify_batch(request: Request, body: BatchVerifyRequest, user: CurrentUser | None = Depends(get_current_user)):
    """Verify many codes concurrently; streams NDJSON items then a summary."""
    limit = get_settings().max_batch_items if user else ANON_BATCH_LIMIT
    if len(body.barcodes) > limit:
        raise HTTPException(status_code=413, detail=f"At most {limit} items per batch" + ("" if user else " without signing in"))
    sem = asyncio.Semaphore(8)

    async def one(code: str) -> dict[str, Any]:
        async with sem:
            try:
                res = await verify_barcode_core(BarcodeVerifyRequest(barcode=code, source="batch"), user)
                return {"type": "item", "data": {"barcode": code, **res.model_dump()}}
            except HTTPException as exc:
                return {"type": "item", "data": {"barcode": code, "verdict": "unknown", "error": exc.detail, "processing_error": True}}
            except Exception as exc:  # noqa: BLE001 - one bad item must not abort the stream
                logger.error("batch_item_failed", barcode=code, error=repr(exc))
                return {"type": "item", "data": {"barcode": code, "verdict": "unknown", "error": "processing failed", "processing_error": True}}

    async def generate():
        jobs = [asyncio.create_task(one(b)) for b in body.barcodes]
        results = []
        for fut in asyncio.as_completed(jobs):
            res = await fut
            results.append(res["data"])
            yield json.dumps(res, default=str) + "\n"
        processed = [r for r in results if not r.get("processing_error")]
        flagged = [r for r in processed if r.get("verdict") in ("suspicious", "counterfeit")]
        recalls = sum(1 for r in processed if r.get("recall_status") == "active")
        by_mfr: dict[str, int] = {}
        for r in flagged:
            if m := r.get("manufacturer"):
                by_mfr[m] = by_mfr.get(m, 0) + 1
        flags = []
        if processed and len(flagged) / len(processed) > 0.15:
            flags.append("High share of flagged items (>15%)")
        if recalls >= 2:
            flags.append("Multiple items with active recalls")
        flags += [f"Multiple flagged items from manufacturer: {m}" for m, c in by_mfr.items() if c >= 2]
        if len(processed) < len(results):
            flags.append(f"{len(results) - len(processed)} item(s) could not be processed; they are NOT counted as failures")
        yield json.dumps({"type": "summary", "data": {
            "total": len(results), "processed": len(processed), "flagged_count": len(flagged),
            "fail_count": len(flagged), "error_count": len(results) - len(processed),
            "active_recall_count": recalls, "flags": flags,
        }}) + "\n"

    return StreamingResponse(generate(), media_type="application/x-ndjson", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/batch-audit")
@limiter.limit("10/minute")
async def batch_audit(request: Request, body: BatchAuditRequest, user: CurrentUser = Depends(require_current_user)):
    """Bind an exported batch report into the audit chain (authenticated only)."""
    verification_id = str(uuid.uuid4())
    audit_hash, status = await _audit(verification_id, {"event_type": "batch_export", "method": "batch_pdf_export", "items": body.items}, user)
    if status == "failed":
        raise HTTPException(status_code=503, detail="Audit trail unavailable; the export was not recorded.")
    return {"audit_hash": audit_hash, "verification_id": verification_id}


# ─────────────────────────────── history & lookup ───────────────────────────────
def _redact(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if k not in ("location", "clinic_id", "user_id", "temperature_c", "humidity_pct")}


@router.get("/history")
async def get_verification_history(user: CurrentUser = Depends(require_current_user)):
    """The caller's own history (clinic admins: their clinic; regulators/admins: all)."""
    if user.role in PRIVILEGED_ROLES:
        rows = await verification_repo.list_all(limit=50)
    elif user.role == "clinic_admin" and user.clinic_id:
        rows = await verification_repo.list_all(filters={"clinic_id": user.clinic_id}, limit=50)
    else:
        rows = await verification_repo.list_by_user(user.user_id, limit=50)
    return {"verifications": rows}


@router.post("/offline-sync")
@limiter.limit("60/minute")
async def sync_offline_verification(request: Request, body: OfflineSyncRequest, user: CurrentUser = Depends(require_current_user)):
    """Record a scan made offline. The client's verdict is stored as an unverified claim."""
    verification_id = body.verification_id or str(uuid.uuid4())
    client_version = request.headers.get("If-Match")
    if client_version:
        existing = await verification_repo.find_by_id(verification_id)
        if existing:
            server_version = str(existing.get("updated_at") or existing.get("created_at") or "")
            if server_version != client_version:
                return JSONResponse(status_code=409, content={
                    "error": "CONFLICT", "message": "Record changed on the server while you were offline.",
                    "client_version": client_version, "server_version": server_version,
                    "server_state": {"verification_id": existing.get("id"), "verdict": existing.get("verdict")},
                    "resolution": "manual_review_required",
                })
    audit_hash, status = await _audit(verification_id, {
        "event_type": "offline_client_report", "method": "offline_cache", "verdict": "unverified_client_claim",
        "drug": body.brand_name, "barcode": body.barcode, "source": body.source, "client_reported_at": body.verified_at,
        "client_claimed_verdict": body.verdict, "client_claimed_confidence": body.confidence,
    }, user)
    if status == "failed":
        raise HTTPException(status_code=503, detail="Audit trail unavailable; retry later.")
    return {"status": "synced", "audit_hash": audit_hash, "recorded_as": "unverified_client_claim"}


@router.get("/{verification_id}")
async def get_verification(verification_id: str, user: CurrentUser | None = Depends(get_current_user)):
    v = await verification_repo.find_by_id(verification_id)
    if not v:
        raise HTTPException(status_code=404, detail="Verification not found")
    owner = v.get("user_id")
    if owner is None:
        return _redact(v)
    if user and (user.user_id == owner or user.role in PRIVILEGED_ROLES or (user.clinic_id and user.clinic_id == v.get("clinic_id"))):
        return v
    raise HTTPException(status_code=404, detail="Verification not found")
