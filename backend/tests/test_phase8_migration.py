"""Disposable PostgreSQL standalone validation without a Unix/TCP listener."""
import subprocess
from pathlib import Path

import pytest

pgserver = pytest.importorskip("pgserver")
BIN = Path(pgserver.__file__).parent / "pginstall" / "bin"
MIGRATION = (Path(__file__).resolve().parents[1] / "migrations" / "phase8_regulatory_sources.sql").read_text()


def _single(data: Path, sql: str) -> str:
    result = subprocess.run([str(BIN / "postgres"), "--single", "-j", "-D", str(data), "postgres"],
                            input=sql, text=True, capture_output=True, timeout=15, check=True)
    output = result.stdout + result.stderr
    assert "ERROR:" not in output, output[-3000:]
    return output


def test_phase8_reapply_constraints_and_rollback(tmp_path):
    data = tmp_path / "pgdata"
    subprocess.run([str(BIN / "initdb"), "-D", str(data), "--no-instructions", "--auth=trust"],
                   capture_output=True, text=True, timeout=15, check=True)
    _single(data, MIGRATION)
    _single(data, MIGRATION)
    _single(data, """
        DO $$
        DECLARE n INTEGER;
        BEGIN
          SELECT count(*) INTO n FROM pg_class WHERE relname IN
            ('regulator_source_revisions','regulator_extracted_alerts','regulator_source_actions','regulator_draft_corrections')
            AND relrowsecurity;
          IF n <> 4 THEN RAISE EXCEPTION 'RLS missing'; END IF;
          INSERT INTO regulator_source_revisions
            (revision,source_id,source_url,content_hash,artifact,retrieved_at,parser_version,status)
            VALUES ('r1','s1','https://cdsco.gov.in/x','h1',decode('01','hex'),now(),'1','PUBLISHED');
          BEGIN
            INSERT INTO regulator_source_revisions
              (revision,source_id,source_url,content_hash,artifact,retrieved_at,parser_version,status)
              VALUES ('r2','s1','https://cdsco.gov.in/y','h2',decode('02','hex'),now(),'1','PUBLISHED');
            RAISE EXCEPTION 'duplicate published revision accepted';
          EXCEPTION WHEN unique_violation THEN NULL; END;
          BEGIN
            INSERT INTO regulator_extracted_alerts VALUES ('missing',1,'{}'::jsonb);
            RAISE EXCEPTION 'missing source accepted';
          EXCEPTION WHEN foreign_key_violation THEN NULL; END;
          BEGIN
            INSERT INTO regulator_source_revisions
              (revision,source_id,source_url,content_hash,artifact,retrieved_at,parser_version,status)
              VALUES ('rollback','s2','https://cdsco.gov.in/z','h3',decode('03','hex'),now(),'1','FETCHED');
            RAISE EXCEPTION 'rollback marker';
          EXCEPTION WHEN raise_exception THEN NULL; END;
          IF EXISTS (SELECT 1 FROM regulator_source_revisions WHERE revision='rollback') THEN
            RAISE EXCEPTION 'failed write survived rollback';
          END IF;
          INSERT INTO regulator_extracted_alerts VALUES ('r1',1,'{"batch_number":"B1"}'::jsonb);
          IF (SELECT record_json->>'batch_number' FROM regulator_extracted_alerts WHERE revision='r1' AND row_number=1) <> 'B1' THEN
            RAISE EXCEPTION 'record retrieval failed';
          END IF;
          INSERT INTO regulator_source_revisions
            (revision,source_id,source_url,content_hash,artifact,retrieved_at,parser_version,status)
            VALUES ('rejected','s3','https://cdsco.gov.in/r','h4',decode('04','hex'),now(),'1','REJECTED');
          IF (SELECT status FROM regulator_source_revisions WHERE revision='rejected') <> 'REJECTED' THEN
            RAISE EXCEPTION 'rejected state unavailable';
          END IF;
        END $$;
    """)
