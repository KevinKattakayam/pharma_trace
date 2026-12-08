"""Canonical, optionally Ed25519-signed portable evidence reports.

Signatures protect report bytes and signer attribution, not medical truth or
physical authenticity. Private keys are supplied only by operator environment.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import unicodedata
from datetime import datetime, timezone

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

CANONICAL_VERSION = "pt-cjson-1"
REPORT_VERSION = "pt-evidence-report-1"
MAX_REPORT_BYTES = 512_000


def _normal(value):
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if isinstance(value, float):
        raise ValueError("floating-point values are unsupported in canonical report v1")
    if isinstance(value, list):
        return [_normal(item) for item in value]
    if isinstance(value, dict):
        normalized = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("canonical object keys must be strings")
            clean = unicodedata.normalize("NFC", key)
            if clean in normalized:
                raise ValueError("canonical key collision after Unicode normalization")
            normalized[clean] = _normal(item)
        return normalized
    raise ValueError(f"unsupported canonical type: {type(value).__name__}")


def canonical_bytes(value: dict) -> bytes:
    """NFC strings, sorted object keys, ordered arrays, integer-only numbers, UTF-8."""
    if not isinstance(value, dict):
        raise ValueError("canonical root must be an object")
    return json.dumps(_normal(value), sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def digest(value: dict) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(value: str) -> bytes:
    return base64.b64decode(value, validate=True)


def report_payload(row: dict) -> dict:
    from models.schemas import VerificationAssessment
    from services.evidence_engine import EvidenceDecision, Observation

    if not isinstance(row.get("assessment"), dict) or not {"physical_authenticity", "chemical_quality"} <= row["assessment"].keys():
        raise ValueError("report lacks required assessment dimensions")
    if not isinstance(row.get("decision"), dict) or "findings" not in row["decision"]:
        raise ValueError("report lacks decision findings")
    raw_observations = row.get("observations") or []
    if len(raw_observations) > 128:
        raise ValueError("report has too many observations")
    observations = [Observation.model_validate(item).model_dump(mode="json") for item in raw_observations]
    ids = {item["evidence_id"] for item in observations}
    if len(ids) != len(observations):
        raise ValueError("duplicate evidence identifiers")
    decision = EvidenceDecision.model_validate(row.get("decision") or {}).model_dump(mode="json")
    if any(not set(f.get("evidence_ids", [])) <= ids for f in decision.get("findings", [])):
        raise ValueError("finding references missing evidence")
    assessment = VerificationAssessment.model_validate(row.get("assessment") or {}).model_dump(mode="json")
    if assessment.get("physical_authenticity") != "not_established" or assessment.get("chemical_quality") != "not_assessed":
        raise ValueError("unsupported physical authenticity or chemical quality assertion")
    context = row.get("context") or {}
    from services.verification_replay import historical_replay

    identity = context.get("identity_resolution") or {}
    limited_identity = {key: identity[key] for key in ("status", "reason") if key in identity}
    allowed_product = {"identifier", "name", "ingredient", "strength", "dosage_form", "release_form",
                       "manufacturer", "jurisdiction", "source", "bundle_version", "review_status", "freshness"}
    limited_identity["candidates"] = [{"product": {key: value for key, value in (candidate.get("product") or {}).items()
            if key in allowed_product}, "score": candidate.get("score"),
            "matched": candidate.get("matched"), "missing": candidate.get("missing")}
            for candidate in identity.get("candidates", [])[:5] if isinstance(candidate, dict)]
    replay_context = context.get("replay") or {}
    allowed_replay = {"format_version", "decision_scope", "rule_policy_version", "identity_resolver_version",
                      "adaptive_recovery_policy_version", "reference_catalog_versions", "evaluated_on",
                      "required_fields", "source_revisions", "source_coverage", "identity_input",
                      "identity_candidate_products", "assessment_mapping_version", "assessment_inputs"}
    replay_result = historical_replay(row, load_configured_source=False)
    payload = {"report_schema_version": REPORT_VERSION, "canonical_version": CANONICAL_VERSION,
               "run_id": row["id"], "parent_run_id": row.get("parent_run_id"),
               "created_at": row.get("created_at"), "decision_schema_version": row.get("schema_version"),
               "policy_version": row.get("policy_version"), "observations": observations,
               "decision": decision, "assessment": assessment, "identity_resolution": limited_identity,
               "recorded_replay_context": {key: value for key, value in replay_context.items() if key in allowed_replay},
               "replayability": replay_result["status"],
               "replay_stages": {name: stage["status"] for name, stage in replay_result["stages"].items()},
               "source_provenance": [{"source_class": parts[0], "source_id": parts[1],
                    "source_revision": parts[2], "freshness": parts[3]} for parts in sorted(
                    {(o.get("source_class"), o.get("source_id"), o.get("source_revision"),
                      o.get("freshness")) for o in observations}, key=lambda parts: tuple(str(part) for part in parts))],
               "limitations": ["This report does not establish physical authenticity or chemical quality.",
                               "Source and image hashes do not prove the underlying claims are true.",
                               "Original photographs are not retained for visual replay."]}
    if len(canonical_bytes(payload)) > MAX_REPORT_BYTES:
        raise ValueError("report exceeds size limit")
    return payload


def export_report(row: dict, *, signing_key_b64: str | None = None,
                  key_id: str | None = None, signed_at: str | None = None) -> dict:
    payload = report_payload(row)
    content_digest = digest(payload)
    report = {"format": REPORT_VERSION, "payload": payload, "content_digest": content_digest,
              "signature": None, "signing_status": "unavailable"}
    signing_key_b64 = signing_key_b64 or os.getenv("PHARMATRACE_REPORT_SIGNING_KEY_B64")
    key_id = key_id or os.getenv("PHARMATRACE_REPORT_KEY_ID")
    if not signing_key_b64 or not key_id:
        return report
    if len(key_id) > 80 or not key_id.isascii():
        raise ValueError("invalid signing key identifier")
    raw = _unb64(signing_key_b64)
    if len(raw) != 32:
        raise ValueError("Ed25519 private key seed must be 32 bytes")
    private = Ed25519PrivateKey.from_private_bytes(raw)
    stamp = signed_at or datetime.now(timezone.utc).isoformat()
    datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    public = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    signed = {"format": REPORT_VERSION, "key_id": key_id, "signed_at": stamp,
              "content_digest": content_digest}
    report["signature"] = {"algorithm": "Ed25519", "key_id": key_id, "signed_at": stamp,
                           "public_key_b64": _b64(public), "value_b64": _b64(private.sign(canonical_bytes(signed)))}
    report["signing_status"] = "signed_trust_unverified"
    return report


def verify_report(report: dict, *, trusted_keys: dict[str, str] | None = None,
                  revoked_ids: set[str] | None = None) -> dict:
    if not isinstance(report, dict) or report.get("format") != REPORT_VERSION:
        return {"status": "unsupported_format"}
    try:
        payload = report["payload"]
        if not isinstance(payload, dict) or "report_schema_version" not in payload or "canonical_version" not in payload:
            return {"status": "invalid_report"}
        if payload["report_schema_version"] != REPORT_VERSION or payload["canonical_version"] != CANONICAL_VERSION:
            return {"status": "unsupported_format"}
        if len(canonical_bytes(payload)) > MAX_REPORT_BYTES:
            return {"status": "invalid_report", "reason": "oversized"}
        if digest(payload) != report["content_digest"]:
            return {"status": "modified_report"}
        report_payload(payload | {"id": payload["run_id"], "context": {"replay": payload.get("recorded_replay_context"),
            "identity_resolution": payload.get("identity_resolution")}, "schema_version": payload.get("decision_schema_version")})
        signature = report.get("signature")
        if not signature:
            return {"status": "unsigned", "digest_valid": True}
        if signature.get("algorithm") != "Ed25519":
            return {"status": "unsupported_signature"}
        public_bytes = _unb64(signature["public_key_b64"])
        signed = {"format": REPORT_VERSION, "key_id": signature["key_id"],
                  "signed_at": signature["signed_at"], "content_digest": report["content_digest"]}
        Ed25519PublicKey.from_public_bytes(public_bytes).verify(_unb64(signature["value_b64"]), canonical_bytes(signed))
        trusted = trusted_keys if trusted_keys is not None else json.loads(os.getenv("PHARMATRACE_REPORT_TRUSTED_KEYS_JSON", "{}"))
        revoked = revoked_ids if revoked_ids is not None else set(filter(None, os.getenv("PHARMATRACE_REPORT_REVOKED_KEYS", "").split(",")))
        if signature["key_id"] in revoked:
            return {"status": "revoked_signer", "digest_valid": True, "signature_valid": True}
        if trusted.get(signature["key_id"]) != signature["public_key_b64"]:
            return {"status": "valid_untrusted_signer", "digest_valid": True, "signature_valid": True}
        return {"status": "valid_trusted_signature", "digest_valid": True, "signature_valid": True}
    except InvalidSignature:
        return {"status": "invalid_signature", "digest_valid": True, "signature_valid": False}
    except (KeyError, TypeError, ValueError, RecursionError, json.JSONDecodeError):
        return {"status": "invalid_report"}
