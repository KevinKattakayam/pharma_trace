"""Bounded local HTTP performance sample; not representative real-data throughput."""
from __future__ import annotations

import asyncio
import json
import os
import statistics
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import jwt

from services.reference_catalog import retrieve_candidates

BASE = os.getenv("PT_FULLSTACK_BASE", "http://127.0.0.1:8008")
SECRET = os.environ["PT_FULLSTACK_JWT_SECRET"]


def summarize(values: list[float]) -> dict:
    sorted_values = sorted(values)
    return {"n": len(values), "p50_ms": round(statistics.median(values), 2),
            "p95_ms": round(sorted_values[int(.95 * (len(values)-1))], 2),
            "max_ms": round(max(values), 2)}


def main() -> None:
    token = jwt.encode({"sub": "synthetic-perf-owner", "role": "user",
                        "exp": datetime.now(timezone.utc) + timedelta(minutes=10)}, SECRET, algorithm="HS256")
    headers = {"Authorization": "Bearer " + token}
    results: dict[str, list[float]] = {}
    with httpx.Client(base_url=BASE, timeout=10, headers=headers) as client:
        def sample(name: str, method: str, path: str, **kwargs) -> dict:
            started = time.perf_counter()
            response = client.request(method, path, **kwargs)
            elapsed = (time.perf_counter() - started) * 1000
            assert response.status_code == 200, (name, response.status_code, response.text[:300])
            results.setdefault(name, []).append(elapsed)
            return response.json()
        parent = sample("barcode_verification_http", "POST", "/api/v1/verify/barcode",
                        json={"barcode": "SYNTHETIC-PERF-" + uuid.uuid4().hex[:8]})
        run_id = parent["evidence_reference"]
        for _ in range(5):
            client.get("/api/v1/health")
        for _ in range(30):
            sample("health_http", "GET", "/api/v1/health")
            sample("history_page_http_sqlite", "GET", "/api/v1/investigation/history?limit=10")
            sample("historical_replay_http", "GET", f"/api/v1/investigation/runs/{run_id}/replay")
            sample("signed_report_http", "GET", f"/api/v1/investigation/runs/{run_id}/report")
        for _ in range(19):
            sample("barcode_verification_http", "POST", "/api/v1/verify/barcode",
                   json={"barcode": "SYNTHETIC-PERF-" + uuid.uuid4().hex[:8]})
    async def catalog() -> list[float]:
        values = []
        for _ in range(100):
            started = time.perf_counter()
            candidates = await retrieve_candidates(name="Synthetic Example")
            assert candidates == []  # public checkout has no licensed CDSCO catalog
            values.append((time.perf_counter() - started) * 1000)
        return values
    results["catalog_absent_candidate_lookup"] = asyncio.run(catalog())
    print(json.dumps({"workload": "single client; local FastAPI/SQLite; synthetic unknown barcode; "
                   "external provider stand-ins unavailable; 5 warmup health calls; no concurrency",
                      "measurements": {key: summarize(values) for key, values in results.items()}}, indent=2))


if __name__ == "__main__":
    main()
