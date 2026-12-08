"""Synthetic image usability, uncertain extraction and linked route acquisition."""
import base64
import io
import uuid
from concurrent.futures import ThreadPoolExecutor

from conftest import auth
from PIL import Image, ImageDraw

from services.adaptive_recovery import plan_recovery
from services.evidence_engine import Observation, SourceClass, evaluate
from services.multimodal import assess_image, extract_printed_fields


def image(fill: str, size: tuple[int, int] = (640, 640)) -> str:
    picture = Image.new("RGB", size, fill)
    ImageDraw.Draw(picture).text((20, 20), "BATCH B123 EXP 12/27", fill="black")
    stream = io.BytesIO()
    picture.save(stream, format="PNG")
    return base64.b64encode(stream.getvalue()).decode()


def test_quality_is_image_usability_not_authenticity():
    small = assess_image(image("white", (200, 200)))
    assert small.state == "requires_improvement"
    assert "low_resolution" in {finding.code for finding in small.findings}
    assert len(small.artifact_hash) == 64
    invalid = assess_image(base64.b64encode(b"not-an-image").decode())
    assert invalid.state == "insufficient_visual_evidence"


def test_image_route_rejects_base64_that_is_not_an_image(client):
    response = client.post("/api/v1/verify/image", json={"image": base64.b64encode(b"not-an-image" * 3).decode()})
    assert response.status_code == 422


def test_image_is_not_sent_to_remote_vision_without_explicit_opt_in(client, valid_image_base64, monkeypatch):
    from routers import verify

    async def forbidden(*args):
        raise AssertionError("remote provider must not receive the image")

    monkeypatch.setattr(verify, "analyze_pill_image", forbidden)
    response = client.post("/api/v1/verify/image", json={"image": valid_image_base64})
    assert response.status_code == 200
    assert response.json()["assessment"]["physical_authenticity"] == "not_established"


def test_printed_fields_preserve_uncertain_provenance():
    fields = extract_printed_fields("run", "Batch No: B123\nExpiry: 12/27\n500 mg\nManufactured by Acme Labs",
                                    image_hash="a" * 64)
    assert {field.claim_type for field in fields} == {"batch", "expiry", "strength", "manufacturer"}
    assert all(field.source_class == SourceClass.user and field.review_status == "unreviewed" for field in fields)
    assert all(field.artifact_hash == "a" * 64 for field in fields)
    assert all(field.original_value and field.normalized_value for field in fields)


def test_candidate_discrimination_and_external_blocker():
    identity = {"status": "ambiguous", "candidates": [
        {"product": {"name": "Alpha", "strength": "500 mg", "manufacturer": "Same"}},
        {"product": {"name": "Alpha", "strength": "1000 mg", "manufacturer": "Same"}}]}
    plan = plan_recovery(identity=identity, observations=[], decision=evaluate([]), regulatory_available=False)
    assert plan.actions[0].action_id == "capture_strength_panel"
    assert plan.actions[0].candidate_partitions == {"1000 mg": 1, "500 mg": 1}
    assert any(action.action_id == "wait_regulatory_source" for action in plan.actions)
    external_only = plan_recovery(identity={"status": "unresolved", "candidates": []}, observations=[
        Observation(evidence_id="b", run_id="r", subject="pack", claim_type="batch",
                    original_value="B1", normalized_value="B1", source_class=SourceClass.user, source_id="user"),
        Observation(evidence_id="e", run_id="r", subject="pack", claim_type="expiry",
                    original_value="2027-01-01", normalized_value="2027-01-01", source_class=SourceClass.user, source_id="user")],
        decision=evaluate([]), regulatory_available=False)
    assert all(action.feasibility == "external_authority" for action in external_only.actions)


def test_unreadable_strength_observation_does_not_close_the_evidence_gap():
    observation = Observation(evidence_id="ocr", run_id="r", subject="package", claim_type="strength",
        original_value="5O0 mg", normalized_value="500 mg", source_class=SourceClass.user,
        source_id="client_supplied_text", quality="unreadable")
    identity = {"status": "ambiguous", "candidates": [
        {"product": {"strength": "500 mg"}}, {"product": {"strength": "1000 mg"}}]}
    result = plan_recovery(identity=identity, observations=[observation], decision=evaluate([observation]))
    assert result.actions[0].action_id == "capture_strength_panel"


def test_incomplete_reference_does_not_promise_identity_resolution():
    identity = {"status": "ambiguous", "candidates": [
        {"product": {"strength": "5 mg"}}, {"product": {"strength": None}},
        {"product": {"strength": "10 mg"}}]}
    result = plan_recovery(identity=identity, observations=[], decision=evaluate([]))
    action = next(a for a in result.actions if a.action_id == "capture_strength_panel")
    assert action.candidates_with_field == 2 and action.total_candidates == 3
    assert "some reference records lack it" in action.reason
    assert plan_recovery(identity=identity, observations=[], decision=evaluate([]), cancelled=True).stop_reason == "user_cancelled"
    assert plan_recovery(identity=identity, observations=[], decision=evaluate([]), budget=0).stop_reason == "acquisition_budget_exhausted"


def test_possible_conflict_requests_targeted_recapture_and_stops_after_retries():
    observations = [Observation(evidence_id=f"e{i}", run_id="r", subject="pack", claim_type="batch",
        original_value=value, normalized_value=value, source_class=source, source_id="source")
        for i, (value, source) in enumerate((("B100", SourceClass.package), ("B1OO", SourceClass.ocr)))]
    decision = evaluate(observations)
    assert decision.findings[0].possible
    plan = plan_recovery(identity={"status": "ambiguous", "candidates": []},
                         observations=observations, decision=decision)
    assert any(action.action_id == "capture_batch_expiry_region" for action in plan.actions)
    stopped = plan_recovery(identity={"status": "ambiguous", "candidates": []},
        observations=observations, decision=decision,
        attempts={"capture_batch_expiry_region": 2, "retake_relevant_region": 2})
    assert not any(action.action_id == "capture_batch_expiry_region" for action in stopped.actions)


def test_authenticated_image_continuation_preserves_decisions(client, offline_externals, monkeypatch):
    from routers import verify

    async def vision(*args):
        return {"available": False, "reason": "offline"}

    async def candidates(**kwargs):
        return []

    monkeypatch.setattr(verify, "analyze_pill_image", vision)
    monkeypatch.setattr(verify, "retrieve_candidates", candidates)
    monkeypatch.setattr(verify.get_settings(), "feature_lasa_guard", False)
    original = client.post("/api/v1/verify/image", headers=auth("owner"),
        json={"image": image("white"), "extracted_text": "Batch B123 Exp 12/27"})
    assert original.status_code == 200, original.text
    first = original.json()
    assert first["image_quality"]["artifact_hash"]
    assert first["assessment"]["identity"] == "unresolved"
    assert first["brand_name"] is None  # full OCR transcript is not a medicine name
    assert first["assessment"]["physical_authenticity"] == "not_established"
    parent_id = first["evidence_reference"]
    assert parent_id
    path = f"/api/v1/verify/evidence/{parent_id}/continue"
    payload = {"operation_id": str(uuid.uuid4()), "image": image("yellow"),
               "extracted_text": "Batch B999 Exp 12/28", "action_id": "capture_batch_expiry_region"}
    assert client.post(path, json=payload).status_code == 401
    assert client.post(path, json=payload, headers=auth("stranger")).status_code == 404
    next_result = client.post(path, json=payload, headers=auth("owner"))
    assert next_result.status_code == 200, next_result.text
    row = next_result.json()
    assert row["parent_run_id"] == parent_id and row["id"] != parent_id
    # Evidence is durable, but the submitted photograph itself is transient.
    assert payload["image"] not in next_result.text
    assert payload["image"] not in client.get(
        f"/api/v1/verify/evidence/{row['id']}", headers=auth("owner")).text
    assert row["assessment"]["physical_authenticity"] == "not_established"
    assert row["assessment"]["chemical_quality"] == "not_assessed"
    assert any(f["rule_id"] == "conflicting_batch" and f["possible"] for f in row["decision"]["findings"])
    assert all(set(f["evidence_ids"]) <= {o["evidence_id"] for o in row["observations"]} for f in row["decision"]["findings"])
    assert client.post(path, json=payload, headers=auth("owner")).json()["id"] == row["id"]
    assert client.post(path, json={**payload, "extracted_text": "Batch B333"}, headers=auth("owner")).status_code == 409
    assert client.post(path, json={**payload, "operation_id": str(uuid.uuid4())}, headers=auth("owner")).json()["id"] == row["id"]
    assert client.post(path, json={**payload, "operation_id": str(uuid.uuid4()),
        "image": image("purple")}, headers=auth("owner")).status_code == 409
    assert client.get(f"/api/v1/verify/evidence/{row['id']}", headers=auth("stranger")).status_code == 404
    assert client.get(f"/api/v1/verify/evidence/{parent_id}", headers=auth("owner")).json()["decision"] == first["evidence_decision"]
    second_path = f"/api/v1/verify/evidence/{row['id']}/continue"
    second = client.post(second_path, json={**payload, "operation_id": str(uuid.uuid4()),
        "image": image("blue"), "extracted_text": "Batch B888"}, headers=auth("owner"))
    assert second.status_code == 200, second.text
    third_path = f"/api/v1/verify/evidence/{second.json()['id']}/continue"
    assert client.post(third_path, json={**payload, "operation_id": str(uuid.uuid4()),
        "image": image("green")}, headers=auth("owner")).status_code == 409


def test_concurrent_distinct_images_cannot_branch_one_parent(client, offline_externals, monkeypatch):
    from routers import verify

    async def vision(*args):
        return {"available": False, "reason": "offline"}

    monkeypatch.setattr(verify, "analyze_pill_image", vision)
    parent = client.post("/api/v1/verify/image", headers=auth("owner"),
        json={"image": image("white")}).json()["evidence_reference"]
    path = f"/api/v1/verify/evidence/{parent}/continue"

    def submit(color):
        return client.post(path, headers=auth("owner"), json={"operation_id": str(uuid.uuid4()),
            "image": image(color), "action_id": "capture_strength_panel"}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(submit, ("yellow", "blue")))
    assert statuses == [200, 409]


def test_expired_parent_and_malformed_references_are_rejected(client, isolated_db, valid_image_base64):
    parent = client.post("/api/v1/verify/image", headers=auth("owner"),
        json={"image": valid_image_base64}).json()["evidence_reference"]
    payload = {"operation_id": str(uuid.uuid4()), "image": image("yellow")}
    assert client.post("/api/v1/verify/evidence/not-a-uuid/continue", headers=auth("owner"),
                       json=payload).status_code == 400
    import sqlite3

    with sqlite3.connect(isolated_db.local.path) as conn:
        conn.execute("UPDATE records SET data=json_set(data,'$.created_at','2020-01-01T00:00:00+00:00') "
                     "WHERE table_name='evidence_runs' AND json_extract(data,'$.id')=?", (parent,))
    assert client.post(f"/api/v1/verify/evidence/{parent}/continue", headers=auth("owner"),
                       json=payload).status_code == 409
