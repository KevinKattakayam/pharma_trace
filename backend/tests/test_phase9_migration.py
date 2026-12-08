"""Disposable standalone PostgreSQL checks for linked evidence decisions."""
import subprocess
from pathlib import Path

import pytest

pgserver = pytest.importorskip("pgserver")
BIN = Path(pgserver.__file__).parent / "pginstall" / "bin"
MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def _single(data: Path, sql: str) -> None:
    result = subprocess.run([str(BIN / "postgres"), "--single", "-j", "-D", str(data), "postgres"],
                            input=sql, text=True, capture_output=True, timeout=15, check=True)
    assert "ERROR:" not in result.stdout + result.stderr, (result.stdout + result.stderr)[-3000:]


def test_phase9_upgrade_reapply_linkage_and_rollback(tmp_path):
    data = tmp_path / "pgdata"
    subprocess.run([str(BIN / "initdb"), "-D", str(data), "--no-instructions", "--auth=trust"],
                   capture_output=True, text=True, timeout=15, check=True)
    _single(data, (MIGRATIONS / "phase7_evidence_runs.sql").read_text())
    phase9 = (MIGRATIONS / "phase9_evidence_continuations.sql").read_text()
    _single(data, phase9)
    _single(data, phase9)
    _single(data, """
        DO $$ BEGIN
          INSERT INTO evidence_runs (id,user_id,schema_version,policy_version,observations,decision,assessment)
          VALUES ('parent','owner','1','1','[]'::jsonb,'{}'::jsonb,'{}'::jsonb);
          INSERT INTO evidence_runs (id,user_id,schema_version,policy_version,observations,decision,assessment,
                                     parent_run_id,input_fingerprint,attempts,context)
          VALUES ('child','owner','1','1','[]'::jsonb,'{}'::jsonb,'{}'::jsonb,
                  'parent','sha256-fixture','{"capture_strength_panel":1}'::jsonb,'{"image_quality":{}}'::jsonb);
          IF (SELECT parent_run_id FROM evidence_runs WHERE id='child') <> 'parent' THEN
            RAISE EXCEPTION 'linked retrieval failed'; END IF;
          BEGIN
            INSERT INTO evidence_runs (id,user_id,schema_version,policy_version,observations,decision,assessment,
                                       parent_run_id,input_fingerprint)
            VALUES ('duplicate','owner','1','1','[]'::jsonb,'{}'::jsonb,'{}'::jsonb,'parent','sha256-fixture');
            RAISE EXCEPTION 'duplicate continuation accepted';
          EXCEPTION WHEN unique_violation THEN NULL; END;
          BEGIN
            INSERT INTO evidence_runs (id,user_id,schema_version,policy_version,observations,decision,assessment,
                                       parent_run_id,input_fingerprint)
            VALUES ('sibling','owner','1','1','[]'::jsonb,'{}'::jsonb,'{}'::jsonb,'parent','different-image');
            RAISE EXCEPTION 'branching continuation accepted';
          EXCEPTION WHEN unique_violation THEN NULL; END;
          BEGIN
            INSERT INTO evidence_runs (id,user_id,schema_version,policy_version,observations,decision,assessment,parent_run_id)
            VALUES ('orphan','owner','1','1','[]'::jsonb,'{}'::jsonb,'{}'::jsonb,'missing');
            RAISE EXCEPTION 'orphan accepted';
          EXCEPTION WHEN foreign_key_violation THEN NULL; END;
          BEGIN
            INSERT INTO evidence_runs (id,user_id,schema_version,policy_version,observations,decision,assessment)
            VALUES ('rolled_back','owner','1','1','[]'::jsonb,'{}'::jsonb,'{}'::jsonb);
            RAISE EXCEPTION 'rollback sentinel';
          EXCEPTION WHEN raise_exception THEN NULL; END;
          IF EXISTS (SELECT 1 FROM evidence_runs WHERE id='rolled_back') THEN
            RAISE EXCEPTION 'transaction rollback failed'; END IF;
          IF NOT (SELECT relrowsecurity FROM pg_class WHERE relname='evidence_runs') THEN
            RAISE EXCEPTION 'RLS disabled'; END IF;
        END $$;
    """)
