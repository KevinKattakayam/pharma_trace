"""Disposable PostgREST privilege check. Requires Docker and local Postgres/PostgREST images.

Run as an operator allowed to use Docker. Creates and removes its own network
and containers; never connects to a configured application or live database.
"""
from __future__ import annotations

import concurrent.futures
import json
import secrets
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import jwt

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "ptv21-" + uuid.uuid4().hex[:10]
NETWORK, PG, REST = PREFIX + "-net", PREFIX + "-pg", PREFIX + "-rest"
PORT = 4399


def docker(*args: str, input_text: str | None = None) -> str:
    proc = subprocess.run(["docker", *args], input=input_text, text=True,
                          capture_output=True, timeout=45, check=False)
    if proc.returncode:
        raise RuntimeError(f"docker {args[0]} failed: {proc.stderr[-1000:]}")
    return proc.stdout.strip()


def check(response: httpx.Response, expected: set[int], label: str) -> None:
    if response.status_code not in expected:
        raise AssertionError(f"{label}: {response.status_code}: {response.text[:500]}")


def main() -> None:
    password = secrets.token_urlsafe(24)
    jwt_secret = secrets.token_urlsafe(48)
    report: dict = {"scope": "disposable Phase 7-10 PostgREST privilege and concurrency check", "checks": []}
    try:
        docker("network", "create", NETWORK)
        docker("run", "-d", "--rm", "--name", PG, "--network", NETWORK,
               "--network-alias", "db", "-e", f"POSTGRES_PASSWORD={password}",
               "-e", "POSTGRES_DB=pt", "postgres:16")
        for _ in range(30):
            ready = subprocess.run(["docker", "exec", PG, "pg_isready", "-U", "postgres", "-d", "pt"],
                                   capture_output=True).returncode == 0
            if ready:
                break
            time.sleep(0.3)
        else:
            raise RuntimeError("disposable PostgreSQL did not become ready")
        sql = """CREATE ROLE anon; CREATE ROLE authenticated;
CREATE ROLE service_role BYPASSRLS;
GRANT USAGE ON SCHEMA public TO anon, authenticated, service_role;
"""
        docker("exec", "-i", PG, "psql", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "pt", input_text=sql)
        for phase in (7, 8, 9, 10):
            file = next((ROOT / "migrations").glob(f"phase{phase}_*.sql"))
            for _ in range(2):
                docker("exec", "-i", PG, "psql", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "pt",
                       input_text=file.read_text())
        report["checks"].append("Phase 7-10 migrations applied twice")
        docker("run", "-d", "--rm", "--name", REST, "--network", NETWORK,
               "-p", f"127.0.0.1:{PORT}:3000", "-e", f"PGRST_DB_URI=postgres://postgres:{password}@db:5432/pt",
               "-e", "PGRST_DB_SCHEMAS=public", "-e", "PGRST_DB_ANON_ROLE=anon",
               "-e", f"PGRST_JWT_SECRET={jwt_secret}", "postgrest/postgrest:v12.2.3")
        base = f"http://127.0.0.1:{PORT}"
        with httpx.Client(timeout=5) as client:
            for _ in range(30):
                try:
                    if client.get(base + "/").status_code in {200, 300, 404}:
                        break
                except httpx.ConnectError:
                    pass
                time.sleep(0.3)
            else:
                raise RuntimeError("disposable PostgREST did not become ready")
            def bearer(role: str) -> dict[str, str]:
                token = jwt.encode({"role": role, "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
                                   jwt_secret, algorithm="HS256")
                return {"Authorization": f"Bearer {token}"}
            service = bearer("service_role")
            anon = bearer("anon")
            authenticated = bearer("authenticated")
            row = {"id": "test-run", "user_id": "synthetic-owner", "schema_version": "1",
                   "policy_version": "1", "observations": [], "decision": {}, "assessment": {}}
            for role, headers in (("anonymous", {}), ("authenticated", authenticated), ("anon JWT", anon)):
                check(client.get(base + "/evidence_runs", headers=headers), {401, 403}, f"{role} evidence read")
                report["checks"].append(f"{role} evidence read denied")
            check(client.post(base + "/evidence_runs", headers=service, json=row), {201}, "service insert")
            response = client.get(base + "/evidence_runs?id=eq.test-run", headers=service)
            check(response, {200}, "service retrieve")
            assert len(response.json()) == 1
            report["checks"].append("service insert and retrieve")
            check(client.post(base + "/evidence_runs", headers=service, json=row), {409}, "duplicate id")
            check(client.patch(base + "/evidence_runs?id=eq.test-run", headers=service,
                               json={"user_id": "other"}), {403}, "service overwrite")
            report["checks"].append("duplicate id and service overwrite rejected")
            check(client.get(base + "/regulator_source_revisions", headers=service), {403},
                  "direct regulatory revision access")
            report["checks"].append("direct regulatory access denied to service role")
            def write_duplicate(_: int) -> int:
                with httpx.Client(timeout=5) as separate:
                    return separate.post(base + "/evidence_runs", headers=service,
                                         json={**row, "id": "concurrent"}).status_code
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                statuses = list(pool.map(write_duplicate, range(8)))
            assert statuses.count(201) == 1 and statuses.count(409) == 7, statuses
            report["checks"].append("concurrent duplicate: one insert, seven conflicts")
        print(json.dumps(report, indent=2))
    finally:
        for container in (REST, PG):
            subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        subprocess.run(["docker", "network", "rm", NETWORK], capture_output=True, check=False)


if __name__ == "__main__":
    main()
