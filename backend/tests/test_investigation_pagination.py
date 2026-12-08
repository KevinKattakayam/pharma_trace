"""Owner-scoped keyset pagination across identical timestamps and concurrent inserts."""
from __future__ import annotations

from conftest import auth

from services.supabase import get_supabase


def _row(number: int, *, user: str = "owner", clinic: str | None = None, stamp: str = "2026-12-08T08:00:00+00:00") -> dict:
    return {"id": f"00000000-0000-4000-8000-{number:012d}", "user_id": user,
            "clinic_id": clinic, "created_at": stamp,
            "assessment": {"identity": "unresolved"}, "policy_version": "test-policy"}


def test_keyset_history_pages_identical_timestamps_and_new_insert(client):
    store = get_supabase().local
    store._insert("evidence_runs", [_row(n) for n in range(1, 7)])
    store._insert("evidence_runs", [_row(90, user="stranger")])
    first = client.get("/api/v1/investigation/history?limit=2", headers=auth("owner"))
    assert first.status_code == 200
    assert first.headers["cache-control"] == "no-store"
    first_data = first.json()
    assert first_data["has_more"] is True
    assert [r["id"] for r in first_data["runs"]] == [_row(6)["id"], _row(5)["id"]]
    store._insert("evidence_runs", [_row(7, stamp="2026-12-08T09:00:00+00:00")])
    ids = [r["id"] for r in first_data["runs"]]
    cursor = first_data["next_cursor"]
    while cursor:
        page = client.get("/api/v1/investigation/history", headers=auth("owner"),
                          params={"limit": 2, "cursor": cursor}).json()
        ids.extend(r["id"] for r in page["runs"])
        cursor = page["next_cursor"]
    assert ids == [_row(n)["id"] for n in range(6, 0, -1)]
    assert len(ids) == len(set(ids))
    assert client.get("/api/v1/investigation/history?limit=2", headers=auth("owner")).json()["runs"][0]["id"] == _row(7)["id"]


def test_history_cursor_owner_tenant_and_integrity(client):
    store = get_supabase().local
    store._insert("evidence_runs", [_row(n, clinic="clinic-a") for n in range(1, 4)])
    page = client.get("/api/v1/investigation/history?limit=1", headers=auth("owner", clinic_id="clinic-a")).json()
    cursor = page["next_cursor"]
    assert cursor
    assert client.get("/api/v1/investigation/history", headers=auth("stranger", clinic_id="clinic-a"),
                      params={"cursor": cursor}).status_code == 400
    assert client.get("/api/v1/investigation/history", headers=auth("owner", clinic_id="clinic-b"),
                      params={"cursor": cursor}).status_code == 400
    assert client.get("/api/v1/investigation/history", headers=auth("owner", clinic_id="clinic-a"),
                      params={"cursor": cursor[:-2] + "xx"}).status_code == 400
    assert client.get("/api/v1/investigation/history", headers=auth("owner", clinic_id="clinic-a"),
                      params={"cursor": "not-base64!"}).status_code == 400
    assert client.get("/api/v1/investigation/history?limit=51", headers=auth("owner")).status_code == 422
    assert client.get("/api/v1/investigation/history").status_code == 401
