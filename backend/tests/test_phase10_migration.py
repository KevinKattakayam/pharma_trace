"""Disposable PostgreSQL standalone acceptance for the history pagination index."""
import subprocess
from pathlib import Path

import pytest

pgserver = pytest.importorskip("pgserver")
BIN = Path(pgserver.__file__).parent / "pginstall" / "bin"
MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def _single(data: Path, sql: str) -> str:
    result = subprocess.run([str(BIN / "postgres"), "--single", "-j", "-D", str(data), "postgres"],
                            input=sql, text=True, capture_output=True, timeout=15, check=True)
    output = result.stdout + result.stderr
    assert "ERROR:" not in output, output[-3000:]
    return output


def test_phase10_upgrade_reapply_and_keyset_order(tmp_path):
    data = tmp_path / "pgdata"
    subprocess.run([str(BIN / "initdb"), "-D", str(data), "--no-instructions", "--auth=trust"],
                   capture_output=True, text=True, timeout=15, check=True)
    for phase in ("phase7_evidence_runs.sql", "phase9_evidence_continuations.sql",
                  "phase10_evidence_history_page.sql", "phase10_evidence_history_page.sql"):
        _single(data, (MIGRATIONS / phase).read_text())
    _single(data, """
        DO $$ BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_indexes WHERE indexname='idx_evidence_runs_owner_history') THEN
            RAISE EXCEPTION 'history index absent'; END IF;
          INSERT INTO evidence_runs (id,user_id,clinic_id,schema_version,policy_version,observations,decision,assessment,created_at)
          VALUES ('a','owner','clinic','1','1','[]','{}','{}','2026-12-08T00:00:00Z'),
                 ('b','owner','clinic','1','1','[]','{}','{}','2026-12-08T00:00:00Z'),
                 ('c','owner','clinic','1','1','[]','{}','{}','2026-12-07T00:00:00Z'),
                 ('foreign','other','clinic','1','1','[]','{}','{}','2026-12-08T00:00:00Z');
          IF (SELECT string_agg(id,',' ORDER BY created_at DESC,id DESC) FROM evidence_runs
              WHERE user_id='owner' AND clinic_id='clinic') <> 'b,a,c' THEN
            RAISE EXCEPTION 'owner ordering failed'; END IF;
          IF (SELECT id FROM evidence_runs WHERE user_id='owner' AND clinic_id='clinic'
              AND (created_at,id) < ('2026-12-08T00:00:00Z'::timestamptz,'a')
              ORDER BY created_at DESC,id DESC LIMIT 1) <> 'c' THEN
            RAISE EXCEPTION 'keyset continuation failed'; END IF;
        END $$;
    """)
