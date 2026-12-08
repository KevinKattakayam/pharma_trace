"""Authenticated regulatory review API against disposable local storage."""
from concurrent.futures import ThreadPoolExecutor

from conftest import auth

from services.regulatory_policy import load_policies
from services.regulatory_snapshot import add_drafts, published_alerts, review_row, stage, transition

URL = "https://cdsco.gov.in/test-alert.csv"
BASE = "/api/v1/regulatory/admin"


def _upload(client, *, headers, source_id="cdsco:test", kind="alert_csv", content=None):
    content = content or f"batch_number,product_name,manufacturer,category,alert_month,source_url\nB1,Medicine,M1,nsq,2025-01,{URL}\n".encode()
    return client.post(f"{BASE}/sources", params={"source_id": source_id, "source_url": URL,
                       "document_type": kind}, headers=headers, content=content)


def test_regulatory_route_requires_auth_and_server_roles(client, monkeypatch, tmp_path):
    from config import get_settings

    store = tmp_path / "regulatory.sqlite"
    monkeypatch.setattr(get_settings(), "regulatory_store_path", str(store))
    assert _upload(client, headers={}).status_code == 401
    assert _upload(client, headers=auth("ordinary", "user")).status_code == 403
    assert _upload(client, headers=auth("reviewer", "regulator")).status_code == 403
    imported = _upload(client, headers=auth("importer", "admin"))
    assert imported.status_code == 200
    revision = imported.json()["revision"]
    assert published_alerts(store) == []
    assert client.post(f"{BASE}/sources/{revision}/publish", headers=auth("ordinary", "user")).status_code == 403
    assert client.post(f"{BASE}/sources/{revision}/publish").status_code == 401
    assert client.post(f"{BASE}/sources/{revision}/publish", headers=auth("reviewer", "regulator")).status_code == 403
    assert client.post(f"{BASE}/sources/{revision}/publish", headers=auth("importer", "admin")).status_code == 409
    row = {"batch_number": "B1", "product_name": "Medicine", "manufacturer": "M1",
           "manufacturer_confirmed": True, "category": "nsq", "alert_month": "2025-01",
           "source_url": URL, "review_notes": "", "dataset": "regulator", "reviewed_by": "forged"}
    corrected = client.patch(f"{BASE}/sources/{revision}/drafts/1", json={"replacement": row},
                             headers=auth("reviewer", "regulator"))
    assert corrected.status_code == 200
    details = client.get(f"{BASE}/sources/{revision}", headers=auth("reviewer", "regulator")).json()
    assert details["rows"][0]["reviewed_by"] == "reviewer"
    assert client.post(f"{BASE}/sources/{revision}/submit", headers=auth("reviewer", "regulator")).status_code == 200
    assert client.post(f"{BASE}/sources/{revision}/approve", headers=auth("reviewer", "regulator")).status_code == 403
    assert client.post(f"{BASE}/sources/{revision}/approve", headers=auth("importer", "admin")).status_code == 409
    assert client.post(f"{BASE}/sources/{revision}/approve", headers=auth("approver", "admin")).status_code == 200
    assert client.post(f"{BASE}/sources/{revision}/publish", headers=auth("approver", "admin")).status_code == 200
    assert published_alerts(store)[0]["source_revision"] == revision
    assert client.get(f"{BASE}/sources/{revision}", headers=auth("ordinary", "user")).status_code == 403


def test_authorized_source_discovery_is_bounded_and_draft_only(client, monkeypatch, tmp_path):
    from config import get_settings

    store = tmp_path / "regulatory.sqlite"
    monkeypatch.setattr(get_settings(), "regulatory_store_path", str(store))
    assert client.get(f"{BASE}/sources").status_code == 401
    assert client.get(f"{BASE}/sources", headers=auth("ordinary", "user")).status_code == 403
    first = _upload(client, headers=auth("importer", "admin"), source_id="cdsco:month-a").json()["revision"]
    second = _upload(client, headers=auth("importer", "admin"), source_id="cdsco:month-b").json()["revision"]
    page = client.get(f"{BASE}/sources", headers=auth("reviewer", "regulator"),
                      params={"limit": 1}).json()
    assert len(page["revisions"]) == 1 and page["has_more"] is True
    later = client.get(f"{BASE}/sources", headers=auth("reviewer", "regulator"),
                       params={"limit": 1, "offset": page["next_offset"]}).json()
    assert {page["revisions"][0]["revision"], later["revisions"][0]["revision"]} == {first, second}
    assert later["has_more"] is False
    selected = client.get(f"{BASE}/sources", headers=auth("reviewer", "regulator"),
                          params={"source_id": "cdsco:month-a"}).json()["revisions"]
    assert len(selected) == 1 and selected[0]["draft_count"] == 1
    assert selected[0]["reviewed_count"] == 0 and selected[0]["status"] == "EXTRACTED_DRAFT"
    assert selected[0]["coverage_state"] == "unestablished"
    assert "artifact" not in selected[0] and "record_json" not in selected[0]
    assert published_alerts(store) == []
    assert client.get(f"{BASE}/sources", headers=auth("reviewer", "regulator"),
                      params={"limit": 51}).status_code == 422


def test_same_actor_cannot_approve_or_edit_reviewed_content(client, monkeypatch, tmp_path):
    from config import get_settings

    store = tmp_path / "regulatory.sqlite"
    monkeypatch.setattr(get_settings(), "regulatory_store_path", str(store))
    revision = _upload(client, headers=auth("same", "admin")).json()["revision"]
    row = {"batch_number": "B1", "product_name": "Medicine", "category": "nsq",
           "alert_month": "2025-01", "source_url": URL}
    assert client.patch(f"{BASE}/sources/{revision}/drafts/1", json={"replacement": row},
                        headers=auth("same", "admin")).status_code == 200
    inventory = client.get(f"{BASE}/sources", headers=auth("another", "regulator")).json()["revisions"]
    assert inventory[0]["record_count"] == 1
    assert inventory[0]["draft_count"] == 0 and inventory[0]["reviewed_count"] == 1
    assert client.post(f"{BASE}/sources/{revision}/submit", headers=auth("same", "admin")).status_code == 200
    assert client.post(f"{BASE}/sources/{revision}/approve", headers=auth("same", "admin")).status_code == 409
    assert client.patch(f"{BASE}/sources/{revision}/drafts/1", json={"replacement": row},
                        headers=auth("another", "regulator")).status_code == 409
    assert client.post(f"{BASE}/sources/{revision}/reject", headers=auth("another", "admin")).status_code == 200
    assert client.post(f"{BASE}/sources/{revision}/publish", headers=auth("another", "admin")).status_code == 409
    assert published_alerts(store) == []


def test_policy_pdf_requires_manual_review_before_activation(client, monkeypatch, tmp_path):
    from config import get_settings

    store = tmp_path / "regulatory.sqlite"
    monkeypatch.setattr(get_settings(), "regulatory_store_path", str(store))
    source = client.post(f"{BASE}/sources", params={"source_id": "cdsco:policy-test", "source_url": URL,
                         "document_type": "policy_pdf"}, headers=auth("importer", "admin"), content=b"%PDF-fixture")
    assert source.status_code == 200
    revision = source.json()["revision"]
    draft = {"record_kind": "policy", "identifier": "TEST", "version": "1", "jurisdiction": "IN",
             "official_url": URL, "effective_on": "2025-01-01", "product_categories": ["test"],
             "required_fields": ["batch"], "review_status": "draft", "publication_status": "draft",
             "source_revision": revision, "dataset": "regulator"}
    assert client.post(f"{BASE}/sources/{revision}/drafts", json={"rows": [draft]},
                       headers=auth("importer", "admin")).status_code == 200
    assert load_policies(store) == []
    assert client.patch(f"{BASE}/sources/{revision}/drafts/1", json={"replacement": draft},
                        headers=auth("reviewer", "regulator")).status_code == 200
    assert client.post(f"{BASE}/sources/{revision}/submit", headers=auth("reviewer", "regulator")).status_code == 200
    assert client.post(f"{BASE}/sources/{revision}/approve", headers=auth("importer", "admin")).status_code == 409
    assert client.post(f"{BASE}/sources/{revision}/approve", headers=auth("approver", "admin")).status_code == 200
    assert client.post(f"{BASE}/sources/{revision}/publish", headers=auth("importer", "admin")).status_code == 200
    assert load_policies(store)[0].source_revision == revision


def test_signed_role_cannot_be_forged_by_request_header(client, monkeypatch, tmp_path):
    from config import get_settings

    monkeypatch.setattr(get_settings(), "regulatory_store_path", str(tmp_path / "regulatory.sqlite"))
    response = _upload(client, headers={**auth("ordinary", "user"), "X-Role": "admin", "X-Actor": "approver"})
    assert response.status_code == 403


def test_legacy_revision_without_import_actor_cannot_be_approved_via_api(client, monkeypatch, tmp_path):
    from config import get_settings

    store = tmp_path / "legacy.sqlite"
    monkeypatch.setattr(get_settings(), "regulatory_store_path", str(store))
    revision = stage(store, source_id="cdsco:legacy", source_url=URL,
                     content=b"legacy", parser_version="old")["revision"]
    row = {"batch_number": "B1", "product_name": "Medicine", "category": "nsq",
           "alert_month": "2025-01", "source_url": URL}
    add_drafts(store, revision, [row])
    transition(store, revision, "EXTRACTED_DRAFT", "old", role="extractor")
    review_row(store, revision, 1, row, "reviewer", role="reviewer")
    transition(store, revision, "REVIEW_REQUIRED", "reviewer", role="reviewer")
    response = client.post(f"{BASE}/sources/{revision}/approve", headers=auth("approver", "admin"))
    assert response.status_code == 409


def test_concurrent_publications_leave_one_current_revision(tmp_path):
    store = tmp_path / "concurrent.sqlite"
    revisions = []
    for number in (1, 2):
        revision = stage(store, source_id="cdsco:concurrent", source_url=URL,
                         content=f"source-{number}".encode(), parser_version="test")["revision"]
        row = {"batch_number": f"B{number}", "product_name": "Medicine", "category": "nsq",
               "alert_month": "2025-01", "source_url": URL}
        add_drafts(store, revision, [row])
        transition(store, revision, "EXTRACTED_DRAFT", "importer", role="extractor")
        review_row(store, revision, 1, row, "reviewer", role="reviewer")
        transition(store, revision, "REVIEW_REQUIRED", "reviewer", role="reviewer")
        transition(store, revision, "APPROVED", "approver", role="approver")
        revisions.append(revision)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda revision: transition(store, revision, "PUBLISHED", "publisher", role="publisher"), revisions))
    assert {record["status"] for record in results} <= {"PUBLISHED", "SUPERSEDED"}
    current = published_alerts(store)
    assert len(current) == 1 and current[0]["source_revision"] in revisions
