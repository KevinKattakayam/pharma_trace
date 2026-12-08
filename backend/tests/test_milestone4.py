"""Replay, report integrity, offline bundle and owner-scoped route regressions."""
from __future__ import annotations

import base64
import copy
import io
import json
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from conftest import auth
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from PIL import Image

from models.schemas import VerificationAssessment
from services.evidence_engine import Observation, SourceClass, evaluate
from services.offline_bundle import BundleStore, create_bundle, create_from_published_store, lookup_alerts, validate_bundle
from services.portable_report import canonical_bytes, export_report, verify_report
from services.verification_replay import compare_decisions, counterfactual, current_reassessment, historical_replay


def _key():
    private = Ed25519PrivateKey.generate()
    return base64.b64encode(private.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())).decode()


def _row():
    run = str(uuid4())
    item = Observation(evidence_id=f"{run}:batch", run_id=run, subject="pack", claim_type="batch",
                       original_value="B100", normalized_value="B100", source_class=SourceClass.user,
                       source_id="test_fixture", source_revision=None)
    decision = evaluate([item], today=date(2026, 12, 8))
    return {"id": run, "schema_version": "1.0", "policy_version": decision.policy_version,
            "observations": [item.model_dump(mode="json")], "decision": decision.model_dump(mode="json"),
            "assessment": VerificationAssessment().model_dump(mode="json"),
            "context": {"replay": {"format_version": "1", "rule_policy_version": decision.policy_version,
                                   "evaluated_on": "2026-12-08", "required_fields": [], "source_revisions": []}}}


def test_canonical_report_vectors_and_signature_trust():
    assert canonical_bytes({"z": "e\u0301", "a": 1}) == b'{"a":1,"z":"\xc3\xa9"}'
    with pytest.raises(ValueError):
        canonical_bytes({"float": 1.0})
    with pytest.raises(ValueError):
        canonical_bytes({"bad": float("nan")})
    with pytest.raises(ValueError):
        canonical_bytes({"e\u0301": 1, "\u00e9": 2})
    row = _row()
    report = export_report(row, signing_key_b64=_key(), key_id="disposable", signed_at="2026-12-08T00:00:00+00:00")
    trusted = {"disposable": report["signature"]["public_key_b64"]}
    assert verify_report(report, trusted_keys=trusted)["status"] == "valid_trusted_signature"
    assert verify_report(report, trusted_keys={})["status"] == "valid_untrusted_signer"
    assert verify_report(report, trusted_keys=trusted, revoked_ids={"disposable"})["status"] == "revoked_signer"
    for path, value in (("observations", []), ("decision", {}), ("policy_version", "changed")):
        altered = copy.deepcopy(report)
        altered["payload"][path] = value
        assert verify_report(altered, trusted_keys=trusted)["status"] == "modified_report"
    altered = copy.deepcopy(report)
    altered["signature"]["value_b64"] = base64.b64encode(b"0" * 64).decode()
    assert verify_report(altered, trusted_keys=trusted)["status"] == "invalid_signature"
    altered = copy.deepcopy(report)
    altered["format"] = "unsupported"
    assert verify_report(altered, trusted_keys=trusted)["status"] == "unsupported_format"
    row["decision"]["findings"] = [{"rule_id": "x", "severity": "high", "interpretation": "fixture",
                                    "evidence_ids": ["missing"]}]
    with pytest.raises(ValueError, match="references"):
        export_report(row)


def test_replay_partial_current_counterfactual_and_comparison():
    row = _row()
    assert historical_replay(row)["status"] == "reproduced"
    legacy = copy.deepcopy(row)
    legacy["context"] = {}
    assert historical_replay(legacy)["status"] == "partial"
    missing_policy = copy.deepcopy(row)
    missing_policy["policy_version"] = "unavailable-old-version"
    assert historical_replay(missing_policy)["status"] == "partial"
    reassessed = current_reassessment(row, as_of=date(2027, 1, 1))
    assert reassessed["mode"] == "current_rules" and reassessed["scope"] == "recorded_observations_only"
    hypothetical = counterfactual(row, edits=[{"evidence_id": row["observations"][0]["evidence_id"],
                                            "normalized_value": "B200"}], as_of=date(2026, 12, 8))
    assert hypothetical["hypothetical"] and not hypothetical["persisted"]
    assert row["observations"][0]["normalized_value"] == "B100"
    child = copy.deepcopy(row)
    child["id"] = str(uuid4())
    child["parent_run_id"] = row["id"]
    child["observations"].append({**row["observations"][0], "evidence_id": child["id"] + ":new",
                                  "run_id": child["id"], "normalized_value": "B200"})
    comparison = compare_decisions(row, child)
    assert comparison["added_evidence_ids"] == [child["id"] + ":new"]
    assert "new_observation" in comparison["causes_supported_by_inputs"]


def test_bundle_freshness_eligibility_signature_and_atomic_rollback(tmp_path):
    now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    record = {"product_id": "P1", "batch": "B1", "source_id": "official:test",
              "source_revision": "rev-1", "source_url": "https://cdsco.gov.in/fixture.pdf",
              "review_status": "reviewed", "publication_status": "published",
              "dataset": "regulator", "superseded": False}
    kwargs = {"created_at": now.isoformat(), "expires_at": (now + timedelta(days=2)).isoformat(),
              "jurisdiction": "IN", "coverage": [{"scope": "test subset", "reviewed": False,
              "complete": False, "current": False}], "records": [record]}
    key = _key()
    first = create_bundle(bundle_id="bundle-1", sequence=1, signing_key_b64=key, key_id="dev", **kwargs)
    trust = {"dev": first["signature"]["public_key_b64"]}
    assert validate_bundle(first, trusted_keys=trust, now=now)["state"] == "partially_covered"
    assert validate_bundle(first, trusted_keys=trust, now=None)["state"] == "freshness_unknown"
    assert validate_bundle(first, trusted_keys=trust, now=now + timedelta(days=3))["state"] == "expired"
    assert validate_bundle(first, trusted_keys=trust, now=now - timedelta(seconds=1))["state"] == "clock_uncertain"
    assert lookup_alerts(first, product_id="P1", batch="B1", trusted_keys=trust, now=now)["matches"]
    assert lookup_alerts(first, product_id="P2", batch="B1", trusted_keys=trust, now=now)["interpretation"] == "no_current_negative_conclusion"
    reviewed_fixture_scope = [{"scope": "test subset only", "reviewed": True, "complete": True,
        "current": True, "dataset": "regulator", "source_id": "official:test", "source_revision": "rev-1",
        "jurisdiction": "IN", "source_as_of": "2026-12-08", "reviewed_coverage": True}]
    scoped = create_bundle(bundle_id="scoped-fixture", sequence=3, signing_key_b64=key, key_id="dev",
        **{**kwargs, "coverage": reviewed_fixture_scope})
    assert validate_bundle(scoped, trusted_keys=trust, now=now)["state"] == "valid_scoped"
    assert lookup_alerts(scoped, product_id="P2", batch="B1", trusted_keys=trust,
                         now=now)["interpretation"] == "no_match_in_reviewed_scope_only"
    store = BundleStore(tmp_path / "bundles")
    assert store.activate(first, trusted_keys=trust, now=now)["status"] == "activated"
    assert store.activate(first, trusted_keys=trust, now=now)["status"] == "already_active"
    altered = copy.deepcopy(first)
    altered["content"]["records"][0]["batch"] = "B9"
    assert validate_bundle(altered, trusted_keys=trust, now=now)["state"] == "invalid"
    with pytest.raises(ValueError):
        store.activate(altered, trusted_keys=trust, now=now)
    assert store.read_active()["content_digest"] == first["content_digest"]
    second = create_bundle(bundle_id="bundle-2", sequence=2, signing_key_b64=key, key_id="dev", **kwargs)
    assert store.activate(second, trusted_keys=trust, now=now)["status"] == "activated"
    assert store.previous.exists() and store.read_active()["content"]["bundle_id"] == "bundle-2"
    with pytest.raises(ValueError, match="older"):
        store.activate(first, trusted_keys=trust, now=now)
    sample = {**record, "dataset": "synthetic"}
    with pytest.raises(ValueError, match="draft"):
        create_bundle(bundle_id="bad", sequence=3, records=[sample], **{k: v for k, v in kwargs.items() if k != "records"})
    disguised = {**record, "source_id": "sample:disguised"}
    with pytest.raises(ValueError, match="draft"):
        create_bundle(bundle_id="bad-id", sequence=3, records=[disguised],
                      **{k: v for k, v in kwargs.items() if k != "records"})


def test_investigation_routes_owner_scope_and_report(client, offline_externals):
    assert client.get("/api/v1/investigation/actor").status_code == 401
    assert client.get("/api/v1/investigation/actor", headers=auth("owner", role="user")).json() == {"role": "user"}
    assert client.get("/api/v1/investigation/actor", headers=auth("reviewer", role="regulator")).json() == {"role": "regulator"}
    scan = client.post("/api/v1/verify/barcode", headers=auth("owner"), json={
        "barcode": "(01)04006381333931(10)B100(17)291231"}).json()
    run_id = scan["evidence_reference"]
    assert run_id
    root = f"/api/v1/investigation/runs/{run_id}"
    assert client.get(root + "/replay").status_code == 401
    assert client.get(root + "/replay", headers=auth("stranger")).status_code == 404
    replayed = client.get(root + "/replay", headers=auth("owner"))
    assert replayed.status_code == 200 and replayed.json()["status"] == "reproduced"
    report = client.get(root + "/report", headers=auth("owner")).json()
    assert report["payload"]["assessment"]["physical_authenticity"] == "not_established"
    assert "user_id" not in report["payload"] and "clinic_id" not in report["payload"]
    assert client.post("/api/v1/investigation/reports/verify", headers=auth("owner"), json=report).json()["status"] == "unsigned"
    lineage = client.get(root + "/lineage", headers=auth("owner")).json()
    assert lineage["head_run_id"] == run_id and len(lineage["runs"]) == 1
    assert client.get(root + "/reassess?as_of=2026-12-08", headers=auth("owner")).json()["mode"] == "current_rules"
    item_id = report["payload"]["observations"][0]["evidence_id"]
    response = client.post(root + "/counterfactual", headers=auth("owner"), json={
        "as_of": "2026-12-08", "edits": [{"evidence_id": item_id, "normalized_value": "hypothesis"}]})
    assert response.status_code == 200 and response.json()["persisted"] is False
    assert client.get(root + "/compare/" + str(uuid4()), headers=auth("owner")).status_code == 404


def test_owner_scoped_continuation_lineage(client, offline_externals, valid_image_base64):
    buffer = io.BytesIO()
    Image.new("RGB", (80, 80), "blue").save(buffer, format="PNG")
    second_image = base64.b64encode(buffer.getvalue()).decode()
    parent = client.post("/api/v1/verify/image", headers=auth("alice"),
        json={"image": valid_image_base64}).json()["evidence_reference"]
    child = client.post(f"/api/v1/verify/evidence/{parent}/continue", headers=auth("alice"),
        json={"operation_id": str(uuid4()), "image": second_image}).json()
    assert child["parent_run_id"] == parent
    path = f"/api/v1/investigation/runs/{parent}/lineage"
    result = client.get(path, headers=auth("alice")).json()
    assert result["head_run_id"] == child["id"]
    assert [item["id"] for item in result["runs"]] == [parent, child["id"]]
    assert result["comparisons"][0]["added_evidence_ids"]
    assert client.get(path, headers=auth("bob")).status_code == 404


def test_bundle_routes_require_roles_and_preserve_active(client, monkeypatch, tmp_path):
    now = datetime.now(timezone.utc)
    key = _key()
    bundle = create_bundle(bundle_id="route-fixture", sequence=1, created_at=(now - timedelta(minutes=1)).isoformat(),
        expires_at=(now + timedelta(days=1)).isoformat(), jurisdiction="IN",
        coverage=[{"scope": "fixture subset", "reviewed": False, "complete": False, "current": False}],
        records=[], signing_key_b64=key, key_id="test-operator")
    monkeypatch.setenv("PHARMATRACE_BUNDLE_DIR", str(tmp_path / "bundles"))
    monkeypatch.setenv("PHARMATRACE_REPORT_TRUSTED_KEYS_JSON", json.dumps({
        "test-operator": bundle["signature"]["public_key_b64"]}))
    endpoint = "/api/v1/investigation/bundles/activate"
    assert client.post(endpoint, json=bundle).status_code == 401
    assert client.post(endpoint, headers=auth("ordinary"), json=bundle).status_code == 403
    assert client.post(endpoint, headers=auth("operator", "admin"), json=bundle).status_code == 200
    manifest = client.get("/api/v1/investigation/bundles/manifest", headers=auth("ordinary")).json()
    assert manifest["state"] == "partially_covered" and manifest["bundle_id"] == "route-fixture"
    altered = copy.deepcopy(bundle)
    altered["content"]["bundle_id"] = "forged"
    assert client.post(endpoint, headers=auth("operator", "admin"), json=altered).status_code == 422
    active = client.get("/api/v1/investigation/bundles/active", headers=auth("ordinary")).json()
    assert active["state"] == "partially_covered" and active["bundle"]["content"]["bundle_id"] == "route-fixture"


def test_empty_published_store_never_invents_offline_coverage(tmp_path):
    now = datetime.now(timezone.utc)
    bundle = create_from_published_store(source_store=tmp_path / "missing.sqlite", bundle_id="empty",
        sequence=1, created_at=now.isoformat(), expires_at=(now + timedelta(days=1)).isoformat(),
        jurisdiction="IN", coverage=[], signing_key_b64=_key(), key_id="disposable")
    assert bundle["content"]["records"] == [] and bundle["content"]["policies"] == []
    assert validate_bundle(bundle, trusted_keys={"disposable": bundle["signature"]["public_key_b64"]},
                           now=now)["state"] == "partially_covered"


def test_signed_report_route_and_trust_are_owner_scoped(client, offline_externals, monkeypatch):
    scan = client.post("/api/v1/verify/barcode", headers=auth("owner"), json={"barcode": "59726-065-30"}).json()
    run_id = scan["evidence_reference"]
    key = _key()
    monkeypatch.setenv("PHARMATRACE_REPORT_SIGNING_KEY_B64", key)
    monkeypatch.setenv("PHARMATRACE_REPORT_KEY_ID", "disposable-route")
    path = f"/api/v1/investigation/runs/{run_id}/report"
    assert client.get(path, headers=auth("other")).status_code == 404
    signed = client.get(path, headers=auth("owner")).json()
    assert signed["signature"]["algorithm"] == "Ed25519"
    assert key not in json.dumps(signed)
    monkeypatch.setenv("PHARMATRACE_REPORT_TRUSTED_KEYS_JSON", json.dumps({
        "disposable-route": signed["signature"]["public_key_b64"]}))
    endpoint = "/api/v1/investigation/reports/verify"
    assert client.post(endpoint, headers=auth("owner"), json=signed).json()["status"] == "valid_trusted_signature"
    tampered = copy.deepcopy(signed)
    tampered["payload"]["assessment"]["identity"] = "resolved"
    assert client.post(endpoint, headers=auth("owner"), json=tampered).json()["status"] == "modified_report"
