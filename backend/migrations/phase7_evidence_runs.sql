-- Phase 7: atomic, versioned evidence envelopes. No legacy records are synthesized.
CREATE TABLE IF NOT EXISTS evidence_runs (
    id TEXT PRIMARY KEY,
    user_id TEXT,
    clinic_id TEXT,
    schema_version TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    observations JSONB NOT NULL CHECK (jsonb_typeof(observations) = 'array' AND jsonb_array_length(observations) <= 128),
    decision JSONB NOT NULL,
    assessment JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_evidence_runs_owner ON evidence_runs(user_id, created_at DESC);
ALTER TABLE evidence_runs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS evidence_runs_owner ON evidence_runs;
-- Evidence is served only through the authenticated API and its service role.
REVOKE ALL ON evidence_runs FROM PUBLIC;
DO $$
DECLARE role_name text;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON evidence_runs FROM %I', role_name);
        END IF;
    END LOOP;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        REVOKE ALL ON evidence_runs FROM service_role;
        GRANT SELECT, INSERT ON evidence_runs TO service_role;
    END IF;
END $$;
