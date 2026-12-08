-- Phase 8: immutable source bytes and reviewed alert revisions. Apply only to
-- an isolated database until PostgreSQL/PostgREST authorization tests pass.
CREATE TABLE IF NOT EXISTS regulator_source_revisions (
    revision TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    source_url TEXT NOT NULL,
    previous_revision TEXT REFERENCES regulator_source_revisions(revision),
    content_hash TEXT NOT NULL,
    artifact BYTEA NOT NULL CHECK (octet_length(artifact) BETWEEN 1 AND 20000000),
    retrieved_at TIMESTAMPTZ NOT NULL,
    publication_date DATE,
    parser_version TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('FETCHED','EXTRACTED_DRAFT','REVIEW_REQUIRED','APPROVED','PUBLISHED','SUPERSEDED','CORRECTED','REJECTED','FAILED')),
    reviewed_by TEXT,
    approved_by TEXT,
    UNIQUE (source_id, content_hash)
);
-- Earlier Phase 8 drafts did not include REJECTED. A rerun must update that
-- constraint as well as creating fresh installations correctly.
ALTER TABLE regulator_source_revisions DROP CONSTRAINT IF EXISTS regulator_source_revisions_status_check;
ALTER TABLE regulator_source_revisions ADD CONSTRAINT regulator_source_revisions_status_check
    CHECK (status IN ('FETCHED','EXTRACTED_DRAFT','REVIEW_REQUIRED','APPROVED','PUBLISHED','SUPERSEDED','CORRECTED','REJECTED','FAILED'));
CREATE INDEX IF NOT EXISTS regulator_source_current ON regulator_source_revisions(source_id,status);
CREATE UNIQUE INDEX IF NOT EXISTS regulator_one_published_revision ON regulator_source_revisions(source_id) WHERE status='PUBLISHED';
CREATE TABLE IF NOT EXISTS regulator_extracted_alerts (
    revision TEXT NOT NULL REFERENCES regulator_source_revisions(revision),
    row_number INTEGER NOT NULL CHECK (row_number > 0),
    record_json JSONB NOT NULL CHECK (jsonb_typeof(record_json)='object'),
    PRIMARY KEY (revision,row_number)
);
CREATE TABLE IF NOT EXISTS regulator_source_actions (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    revision TEXT NOT NULL REFERENCES regulator_source_revisions(revision),
    state TEXT NOT NULL,
    actor TEXT NOT NULL,
    role TEXT NOT NULL,
    acted_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS regulator_draft_corrections (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    revision TEXT NOT NULL REFERENCES regulator_source_revisions(revision),
    row_number INTEGER NOT NULL,
    original_json JSONB NOT NULL,
    corrected_json JSONB NOT NULL,
    actor TEXT NOT NULL,
    corrected_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (revision,row_number) REFERENCES regulator_extracted_alerts(revision,row_number)
);
ALTER TABLE regulator_source_revisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE regulator_extracted_alerts ENABLE ROW LEVEL SECURITY;
ALTER TABLE regulator_source_actions ENABLE ROW LEVEL SECURITY;
ALTER TABLE regulator_draft_corrections ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON regulator_source_revisions,regulator_extracted_alerts,regulator_source_actions,regulator_draft_corrections FROM PUBLIC;
DO $$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon','authenticated','service_role'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=role_name) THEN
            EXECUTE format('REVOKE ALL ON regulator_source_revisions,regulator_extracted_alerts,regulator_source_actions,regulator_draft_corrections FROM %I',role_name);
        END IF;
    END LOOP;
END $$;
