"""Frozen synthetic replay, integrity and offline-bundle engineering scenarios.

No scenario represents a real medicine, source artifact or clinical validation.
"""
from __future__ import annotations

import base64
import copy
import json
import statistics
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

from models.schemas import VerificationAssessment
from services.evidence_engine import Observation, SourceClass, evaluate
from services.offline_bundle import BundleStore, create_bundle, validate_bundle
from services.portable_report import export_report, verify_report
from services.verification_replay import compare_decisions, current_reassessment, historical_replay

VERSION = "synthetic-m4-engineering-2026-12-08-v1"


def _key() -> str:
    return base64.b64encode(Ed25519PrivateKey.generate().private_bytes(
        Encoding.Raw, PrivateFormat.Raw, NoEncryption())).decode()


def _row() -> dict:
    observation = Observation(evidence_id="synthetic-run:batch", run_id="synthetic-run", subject="pack",
        claim_type="batch", original_value="B100", normalized_value="B100",
        source_class=SourceClass.synthetic, source_id="synthetic_fixture")
    decision = evaluate([observation], today=date(2026, 12, 8))
    return {"id": "synthetic-run", "schema_version": "1.0", "policy_version": decision.policy_version,
            "observations": [observation.model_dump(mode="json")], "decision": decision.model_dump(mode="json"),
            "assessment": VerificationAssessment().model_dump(mode="json"),
            "context": {"replay": {"format_version": "1", "rule_policy_version": decision.policy_version,
                "evaluated_on": "2026-12-08", "required_fields": [], "source_revisions": [], "source_coverage": "unknown"}}}


def _case(rows: list[dict], identifier: str, expected, function):
    start = time.perf_counter()
    try:
        actual = function()
    except (ValueError, KeyError, TypeError) as exc:
        actual = type(exc).__name__
    rows.append({"id": identifier, "expected": expected, "actual": actual,
                 "correct": actual == expected, "latency_ms": round((time.perf_counter() - start) * 1000, 3)})


def run() -> dict:
    row = _row()
    replay_rows = []
    _case(replay_rows, "stable", "reproduced", lambda: historical_replay(row)["status"])
    legacy = copy.deepcopy(row)
    legacy["context"] = {}
    _case(replay_rows, "missing_context", "partial", lambda: historical_replay(legacy)["status"])
    old_policy = copy.deepcopy(row)
    old_policy["policy_version"] = "unavailable"
    _case(replay_rows, "missing_policy", "partial", lambda: historical_replay(old_policy)["status"])
    altered = copy.deepcopy(row)
    altered["observations"][0].update(claim_type="gtin_check_digit", normalized_value="invalid",
                                       source_class="machine_readable_package")
    _case(replay_rows, "changed_observation", "diverged", lambda: historical_replay(altered)["status"])
    child = copy.deepcopy(row)
    child["id"] = "synthetic-child"
    child["observations"].append({**row["observations"][0], "evidence_id": "synthetic-child:new",
                                  "run_id": "synthetic-child", "normalized_value": "B200"})
    _case(replay_rows, "added_continuation", "new_observation",
          lambda: compare_decisions(row, child)["causes_supported_by_inputs"][0])
    coverage = copy.deepcopy(row)
    coverage["context"]["replay"]["source_coverage"] = "partial"
    _case(replay_rows, "changed_coverage", "changed_source_coverage",
          lambda: compare_decisions(row, coverage)["causes_supported_by_inputs"][0])
    _case(replay_rows, "current_rules_reassessment", "current_rules",
          lambda: current_reassessment(row, as_of=date(2027, 1, 1))["mode"])
    missing_source = copy.deepcopy(row)
    _case(replay_rows, "unknown_source_revision_explicit", True,
          lambda: any("source revision is unknown" in text for text in historical_replay(missing_source)["limitations"]))
    policy_change = copy.deepcopy(row)
    policy_change["policy_version"] = "future-policy"
    _case(replay_rows, "policy_change_detected", "changed_policy",
          lambda: compare_decisions(row, policy_change)["causes_supported_by_inputs"][0])
    assessment_only = copy.deepcopy(row)
    assessment_only["assessment"]["identity"] = "ambiguous"
    _case(replay_rows, "unknown_cause_not_invented", "unknown_cause",
          lambda: compare_decisions(row, assessment_only)["causes_supported_by_inputs"][0])

    key = _key()
    signed = export_report(row, signing_key_b64=key, key_id="ephemeral", signed_at="2026-12-08T00:00:00+00:00")
    trusted = {"ephemeral": signed["signature"]["public_key_b64"]}
    integrity_rows = []
    _case(integrity_rows, "unmodified", "valid_trusted_signature", lambda: verify_report(signed, trusted_keys=trusted)["status"])
    _case(integrity_rows, "unknown_signer", "valid_untrusted_signer", lambda: verify_report(signed, trusted_keys={})["status"])
    for identifier, field, value in (("changed_decision", "decision", {}), ("changed_policy", "policy_version", "other"),
                                     ("removed_evidence", "observations", [])):
        changed = copy.deepcopy(signed)
        changed["payload"][field] = value
        _case(integrity_rows, identifier, "modified_report", lambda changed=changed: verify_report(changed, trusted_keys=trusted)["status"])
    wrong_signature = copy.deepcopy(signed)
    wrong_signature["signature"]["value_b64"] = base64.b64encode(b"0" * 64).decode()
    _case(integrity_rows, "invalid_signature", "invalid_signature",
          lambda: verify_report(wrong_signature, trusted_keys=trusted)["status"])
    unsupported = copy.deepcopy(signed)
    unsupported["format"] = "unknown"
    _case(integrity_rows, "unsupported_format", "unsupported_format",
          lambda: verify_report(unsupported, trusted_keys=trusted)["status"])
    _case(integrity_rows, "truncated", "invalid_report",
          lambda: verify_report({"format": signed["format"], "payload": {}}, trusted_keys=trusted)["status"])
    missing_ref = copy.deepcopy(signed)
    missing_ref["payload"]["decision"]["findings"] = [{"rule_id": "synthetic", "evidence_ids": ["absent"]}]
    _case(integrity_rows, "changed_evidence_reference", "modified_report",
          lambda: verify_report(missing_ref, trusted_keys=trusted)["status"])
    _case(integrity_rows, "unsigned_report", "unsigned",
          lambda: verify_report(export_report(row), trusted_keys=trusted)["status"])

    now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    kwargs = {"created_at": now.isoformat(), "expires_at": (now + timedelta(days=2)).isoformat(),
              "jurisdiction": "IN", "coverage": [{"scope": "synthetic subset", "reviewed": False,
              "complete": False, "current": False}], "records": []}
    bundle = create_bundle(bundle_id="synthetic-1", sequence=1, signing_key_b64=key, key_id="ephemeral", **kwargs)
    bundle_rows = []
    _case(bundle_rows, "partial_coverage", "partially_covered", lambda: validate_bundle(bundle, trusted_keys=trusted, now=now)["state"])
    _case(bundle_rows, "expired", "expired", lambda: validate_bundle(bundle, trusted_keys=trusted, now=now + timedelta(days=3))["state"])
    _case(bundle_rows, "clock_unknown", "freshness_unknown", lambda: validate_bundle(bundle, trusted_keys=trusted, now=None)["state"])
    _case(bundle_rows, "clock_rollback", "clock_uncertain", lambda: validate_bundle(bundle, trusted_keys=trusted, now=now - timedelta(seconds=1))["state"])
    tampered = copy.deepcopy(bundle)
    tampered["content"]["jurisdiction"] = "XX"
    _case(bundle_rows, "tampered", "invalid", lambda: validate_bundle(tampered, trusted_keys=trusted, now=now)["state"])
    _case(bundle_rows, "unknown_signer", "untrusted_signer", lambda: validate_bundle(bundle, trusted_keys={}, now=now)["state"])
    incompatible = copy.deepcopy(bundle)
    incompatible["format"] = "future"
    _case(bundle_rows, "unsupported_version", "incompatible", lambda: validate_bundle(incompatible, trusted_keys=trusted, now=now)["state"])
    wrong_signature = copy.deepcopy(bundle)
    wrong_signature["signature"]["value_b64"] = base64.b64encode(b"0" * 64).decode()
    _case(bundle_rows, "incorrect_signature", "invalid",
          lambda: validate_bundle(wrong_signature, trusted_keys=trusted, now=now)["state"])
    unsigned = create_bundle(bundle_id="unsigned", sequence=1, **kwargs)
    _case(bundle_rows, "unsigned_rejected", "unsigned",
          lambda: validate_bundle(unsigned, trusted_keys=trusted, now=now)["state"])
    with tempfile.TemporaryDirectory(prefix="pt-m4-bundle-") as directory:
        store = BundleStore(Path(directory))
        store.activate(bundle, trusted_keys=trusted, now=now)
        def rejected_update_digest():
            try:
                store.activate(tampered, trusted_keys=trusted, now=now)
            except ValueError:
                return store.read_active()["content_digest"]
            return "unexpectedly_accepted"
        _case(bundle_rows, "interrupted_bad_update", bundle["content_digest"],
              rejected_update_digest)
        newer = create_bundle(bundle_id="synthetic-2", sequence=2, signing_key_b64=key, key_id="ephemeral", **kwargs)
        store.activate(newer, trusted_keys=trusted, now=now)
        _case(bundle_rows, "retained_previous", bundle["content_digest"],
              lambda: json.loads(store.previous.read_text())["content_digest"])
    def summary(rows):
        return {"cases": len(rows), "correct": sum(item["correct"] for item in rows),
                "mean_latency_ms": round(statistics.mean(item["latency_ms"] for item in rows), 3), "rows": rows}
    return {"version": VERSION, "dataset": "synthetic engineering scenarios; no real medicine or user sessions",
            "replay": summary(replay_rows), "integrity": summary(integrity_rows), "bundle": summary(bundle_rows)}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
