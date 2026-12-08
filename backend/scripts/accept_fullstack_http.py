"""Genuine HTTP acceptance against run_fullstack_synthetic.py; no API mocks here."""
from __future__ import annotations

import base64
import concurrent.futures
import json
import os
import statistics
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import jwt

BASE = os.getenv("PT_FULLSTACK_BASE", "http://127.0.0.1:8008")
SECRET = os.environ["PT_FULLSTACK_JWT_SECRET"]
FIXTURE = Path(os.getenv("PT_FULLSTACK_FIXTURE", str(Path(tempfile.gettempdir()) / "pharmatrace-browser-fixtures/serif_clean-raw.png")))


def token(user: str, *, clinic: str | None = None, role: str = "user") -> str:
    payload = {"sub": user, "role": role, "exp": datetime.now(timezone.utc) + timedelta(minutes=10)}
    if clinic:
        payload["clinic_id"] = clinic
    return jwt.encode(payload, SECRET, algorithm="HS256")


def main() -> None:
    owner = {"Authorization": "Bearer " + token("synthetic-owner", clinic="synthetic-clinic")}
    stranger = {"Authorization": "Bearer " + token("other-owner", clinic="synthetic-clinic")}
    other_clinic = {"Authorization": "Bearer " + token("synthetic-owner", clinic="other-clinic")}
    report = {"kind": "real FastAPI HTTP + disposable SQLite; external provider functions unavailable", "checks": [],
              "latency_ms": {}}
    with httpx.Client(base_url=BASE, timeout=20) as client:
        def call(name: str, method: str, path: str, *, headers=owner, expected=200, **kwargs):
            started = time.perf_counter()
            response = client.request(method, path, headers=headers, **kwargs)
            report["latency_ms"].setdefault(name, []).append(round((time.perf_counter()-started)*1000, 2))
            assert response.status_code == expected, (name, response.status_code, response.text[:500])
            report["checks"].append(name)
            return response.json()
        call("health", "GET", "/api/v1/health")
        image = base64.b64encode(FIXTURE.read_bytes()).decode()
        barcode = call("barcode verification", "POST", "/api/v1/verify/barcode",
                       json={"barcode": "SYNTHETIC-UNKNOWN-" + uuid.uuid4().hex[:8],
                             "printed": {"brand_name": "Synthetic Example", "strength": "500 mg"}})
        assert barcode["evidence_persistence"] == "recorded"
        assert barcode["assessment"]["physical_authenticity"] == "not_established"
        assert barcode["assessment"]["chemical_quality"] == "not_assessed"
        assert barcode["assessment"]["regulatory_alert"] in {"unavailable", "insufficient_evidence"}
        assert barcode["identity_resolution"]["status"] != "resolved"
        run_id = barcode["evidence_reference"]
        assert run_id
        image_result = call("image verification", "POST", "/api/v1/verify/image",
                            json={"image": image, "extracted_text": "BRAND: SYNTHETIC EXAMPLE\nSTRENGTH: 500 mg\nBATCH: TEST001",
                                  "allow_external_vision": False})
        assert image_result["evidence_persistence"] == "recorded"
        evidence = call("owner evidence retrieval", "GET", f"/api/v1/verify/evidence/{run_id}")
        assert evidence["id"] == run_id
        call("unauthenticated evidence denied", "GET", f"/api/v1/verify/evidence/{run_id}", headers={}, expected=401)
        call("cross-owner evidence denied", "GET", f"/api/v1/verify/evidence/{run_id}", headers=stranger, expected=404)
        call("cross-clinic evidence denied", "GET", f"/api/v1/verify/evidence/{run_id}", headers=other_clinic, expected=404)
        first = call("history first page", "GET", "/api/v1/investigation/history?limit=1")
        assert first["has_more"] and first["next_cursor"]
        second = call("history next page", "GET", "/api/v1/investigation/history",
                      params={"limit": 1, "cursor": first["next_cursor"]})
        assert first["runs"][0]["id"] != second["runs"][0]["id"]
        call("cross-owner cursor denied", "GET", "/api/v1/investigation/history",
             headers=stranger, params={"cursor": first["next_cursor"]}, expected=400)
        call("historical replay", "GET", f"/api/v1/investigation/runs/{run_id}/replay")
        call("current-source reassessment", "GET", f"/api/v1/investigation/runs/{run_id}/reassess",
             params={"as_of": datetime.now(timezone.utc).date().isoformat(), "include_sources": "true"})
        call("cross-owner replay denied", "GET", f"/api/v1/investigation/runs/{run_id}/replay",
             headers=stranger, expected=404)
        portable = call("signed report export", "GET", f"/api/v1/investigation/runs/{run_id}/report")
        assert portable["signature"] and portable["signing_status"] == "signed_trust_unverified"
        status = call("signed report verification", "POST", "/api/v1/investigation/reports/verify", json=portable)
        assert status["status"] == "valid_trusted_signature", status
        tampered = json.loads(json.dumps(portable))
        tampered["payload"]["decision"]["policy_version"] = "tampered"
        invalid = call("tampered report rejected", "POST", "/api/v1/investigation/reports/verify", json=tampered)
        assert invalid["status"] != "valid_trusted_signature"
        call("ordinary regulatory administration denied", "GET", "/api/v1/regulatory/admin/sources", expected=403)
        call("malformed image rejected", "POST", "/api/v1/verify/image", json={"image": "not-base64"}, expected=422)
        continuation = call("evidence continuation", "POST", f"/api/v1/verify/evidence/{run_id}/continue",
                            json={"operation_id": str(uuid.uuid4()), "image": image,
                                  "extracted_text": "STRENGTH: 500 mg", "action_id": "capture_strength_panel"})
        child = continuation.get("evidence_reference") or continuation.get("id")
        assert child
        lineage = call("decision lineage", "GET", f"/api/v1/investigation/runs/{run_id}/lineage")
        assert lineage["head_run_id"] == child
        call("cross-owner continuation denied", "POST", f"/api/v1/verify/evidence/{run_id}/continue",
             headers=stranger, json={"operation_id": str(uuid.uuid4()), "image": image}, expected=404)
        # A second child with a different operation key cannot branch the decision.
        call("conflicting continuation rejected", "POST", f"/api/v1/verify/evidence/{run_id}/continue",
             json={"operation_id": str(uuid.uuid4()), "image": image, "extracted_text": "STRENGTH: 1000 mg",
                   "action_id": "capture_strength_panel"}, expected=409)
        assert call("parent remains readable", "GET", f"/api/v1/verify/evidence/{run_id}")["id"] == run_id
        concurrent_parent = call("concurrent parent created", "POST", "/api/v1/verify/barcode",
                                 json={"barcode": "SYNTHETIC-CONCURRENT-" + uuid.uuid4().hex[:8]})["evidence_reference"]
        def attempt(text: str) -> int:
            with httpx.Client(base_url=BASE, timeout=15, headers=owner) as separate:
                return separate.post(f"/api/v1/verify/evidence/{concurrent_parent}/continue",
                                     json={"operation_id": str(uuid.uuid4()), "image": image,
                                           "extracted_text": text, "action_id": "capture_strength_panel"}).status_code
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(attempt, ["STRENGTH: 500 mg", "STRENGTH: 1000 mg"]))
        assert sorted(statuses) == [200, 409], statuses
        report["checks"].append("concurrent competing continuations: one persisted, one rejected")
    report["latency_summary_ms"] = {name: {"n": len(samples), "median": round(statistics.median(samples), 2),
                                            "max": max(samples)} for name, samples in report["latency_ms"].items()}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
