import asyncio

import pytest

from models.schemas import VerificationAssessment
from services.evidence_engine import Observation, SourceClass, evaluate
from services.evidence_store import read_run, save_run


@pytest.mark.asyncio
async def test_evidence_run_round_trip_and_owner_isolation():
    item = Observation(evidence_id="run-1:0", run_id="run-1", subject="pack", claim_type="batch",
                       original_value="A1", normalized_value="A1", source_class=SourceClass.user, source_id="printed_label")
    decision = evaluate([item])
    await asyncio.wait_for(save_run("run-1", [item], decision, VerificationAssessment(), user_id="alice", clinic_id=None), timeout=3)
    row = await asyncio.wait_for(read_run("run-1", user_id="alice", clinic_id=None), timeout=3)
    assert row["observations"][0]["source_class"] == "user_observation"
    assert row["observations"][0]["source_revision"] is None
    assert await read_run("run-1", user_id="bob", clinic_id=None) is None
    assert await read_run("run-1", user_id=None, clinic_id=None) is None


@pytest.mark.asyncio
async def test_concurrent_retries_preserve_original_and_reject_other_owners():
    from services.supabase import get_supabase

    async def save(owner="alice", name="A1"):
        item = Observation(evidence_id="run-2:0", run_id="run-2", subject="pack", claim_type="batch",
                           original_value=name, normalized_value=name, source_class=SourceClass.synthetic, source_id="fixture")
        return await save_run("run-2", [item], evaluate([item]), VerificationAssessment(),
                              user_id=owner, clinic_id="clinic-a")

    results = await asyncio.gather(*(save() for _ in range(8)))
    assert all(result == results[0] for result in results)
    with pytest.raises(ValueError, match="conflicting"):
        await save(name="B2")
    import sqlite3

    with pytest.raises(sqlite3.IntegrityError):
        await save(owner="bob")
    assert await read_run("run-2", user_id="alice", clinic_id="clinic-b") is None
    rows = await get_supabase().query("evidence_runs")
    assert len(rows) == 1 and rows[0]["observations"][0]["original_value"] == "A1"
    assert rows[0]["observations"][0]["source_class"] == "synthetic_test"


@pytest.mark.asyncio
async def test_invalid_reference_never_writes():
    from services.evidence_engine import EvidenceDecision, Finding

    decision = EvidenceDecision(findings=[
        Finding(rule_id="test", severity="high", interpretation="test", evidence_ids=["missing"])
    ])
    with pytest.raises(ValueError, match="references"):
        await save_run("invalid", [], decision, VerificationAssessment(), user_id="alice", clinic_id=None)
    assert await read_run("invalid", user_id="alice", clinic_id=None) is None


def test_authenticated_evidence_round_trip(client, offline_externals):
    from uuid import uuid4

    from conftest import auth

    prefix = "/api/v1/verify"
    scan = client.post(f"{prefix}/barcode", headers=auth("alice"), json={
        "barcode": "(01)04006381333931(10)CODE(17)291231",
        "printed": {"batch_no": "LABEL", "expiry_date": "12/2028"},
    }).json()
    assert scan["evidence_persistence"] == "recorded"
    assert scan["assessment"]["physical_authenticity"] == "not_established"
    assert scan["assessment"]["chemical_quality"] == "not_assessed"
    assert scan["assessment"]["regulatory_alert"] == "unavailable"
    path = f"{prefix}/evidence/{scan['verification_id']}"
    result = client.get(path, headers=auth("alice")).json()
    assert result["decision"] == scan["evidence_decision"]
    ids = {item["evidence_id"] for item in result["observations"]}
    findings = {f["rule_id"]: f for f in result["decision"]["findings"]}
    assert {"conflicting_batch", "conflicting_expiry"} <= findings.keys()
    assert all(set(f["evidence_ids"]) <= ids and f["possible"] for f in findings.values())
    assert client.get(path, headers=auth("bob")).status_code == 404
    assert client.get(path).status_code == 401
    assert client.get(f"{prefix}/evidence/{uuid4()}", headers=auth("alice")).status_code == 404
    assert client.get(f"{prefix}/evidence/invalid", headers=auth("alice")).status_code == 400


@pytest.mark.parametrize("lookup, expected", [(None, "unavailable"), ({"lookup_status": "not_found"}, "not_found")])
def test_ndc_assessment_distinguishes_outage_from_miss(client, offline_externals, lookup, expected):
    offline_externals["ndc"] = lookup
    result = client.post("/api/v1/verify/barcode", json={"barcode": "12345-6789-01"}).json()
    assert result["assessment"]["record_existence"] == expected
    assert ("registry_miss" in result["verdict_reasons"]) == (expected == "not_found")


def test_image_partial_identity_survives_storage_failure(client, offline_externals, monkeypatch, valid_image_base64):
    from models.exceptions import DatabaseWriteError
    from routers import verify

    async def image(*args):
        return {"available": True, "analysis": {"possible_drug": "uncertain candidate"}}

    async def fail(*args, **kwargs):
        raise DatabaseWriteError("private connection details")

    monkeypatch.setattr(verify, "analyze_pill_image", image)
    monkeypatch.setattr(verify, "save_run", fail)
    response = client.post("/api/v1/verify/image", json={"image": valid_image_base64, "allow_external_vision": True})
    result = response.json()
    assert result["assessment"]["identity"] == "ambiguous"
    assert result["assessment"]["record_existence"] == "unavailable"
    assert result["evidence_persistence"] == "failed"
    assert result["evidence_decision"]["suggested_actions"]
    assert "private connection details" not in response.text


@pytest.mark.asyncio
async def test_disposable_sqlite_rolls_back_partial_batch():
    import sqlite3

    from services.supabase import get_supabase

    local = get_supabase().local
    with pytest.raises(sqlite3.IntegrityError):
        await local.insert("evidence_runs", [{"id": "duplicate"}, {"id": "duplicate"}])
    assert await local.query("evidence_runs", {"id": "duplicate"}, 1, None, False) == []


def test_batch_and_image_return_persisted_evidence(client, offline_externals, monkeypatch, valid_image_base64):
    import json

    from conftest import auth

    from routers import verify

    async def image(*args):
        return {"available": False}

    monkeypatch.setattr(verify, "analyze_pill_image", image)
    headers = auth("alice")
    path = "/api/v1/verify"
    image_result = client.post(f"{path}/image", headers=headers, json={"image": valid_image_base64}).json()
    assert image_result["assessment"]["identity"] == "unresolved"
    assert image_result["evidence_persistence"] == "recorded"
    assert image_result["evidence_reference"] == image_result["verification_id"]
    assert client.get(f"{path}/evidence/{image_result['evidence_reference']}", headers=headers).status_code == 200

    offline_externals["serial"] = {"verified": False, "available": True}
    response = client.post(f"{path}/batch", headers=headers, json={"barcodes": ["(01)04006381333931(21)S1"]})
    result = json.loads(response.text.splitlines()[0])["data"]
    assert result["assessment"]["serialized_identifier"] == "rejected"
    assert result["assessment"]["physical_authenticity"] == "not_established"
    assert any(f["rule_id"] == "serial_rejected" for f in result["evidence_decision"]["findings"])
    assert result["evidence_persistence"] == "recorded"


@pytest.mark.parametrize("payload,expected", [
    ({"verified": True}, "verified_issued"),
    ({"verified": False}, "rejected"),
    (["unexpected provider body"], "authority_unavailable"),
])
def test_issuer_reply_is_not_a_physical_authenticity_claim(client, offline_externals, monkeypatch, payload, expected):
    import respx

    from config import get_settings
    from routers import verify
    from services.manufacturer_verification import verify_serialized_package

    url = "https://issuer.example.test/verify"
    monkeypatch.setattr(get_settings(), "manufacturer_verification_url", url)
    monkeypatch.setattr(verify, "verify_serialized_package", verify_serialized_package)
    with respx.mock as mock:
        mock.post(url).respond(200, json=payload)
        response = client.post("/api/v1/verify/barcode", json={"barcode": "(01)04006381333931(21)S1"})
    assert response.status_code == 200
    result = response.json()
    assert result["assessment"]["serialized_identifier"] == expected
    assert result["assessment"]["physical_authenticity"] == "not_established"
    assert result["assessment"]["chemical_quality"] == "not_assessed"
