-- Phase 9: linked evidence decisions. Apply after Phase 7, on a disposable
-- database first; no historical evidence or decision is rewritten.
ALTER TABLE evidence_runs ADD COLUMN IF NOT EXISTS parent_run_id TEXT REFERENCES evidence_runs(id);
ALTER TABLE evidence_runs ADD COLUMN IF NOT EXISTS input_fingerprint TEXT;
ALTER TABLE evidence_runs ADD COLUMN IF NOT EXISTS attempts JSONB;
ALTER TABLE evidence_runs ADD COLUMN IF NOT EXISTS context JSONB;
CREATE INDEX IF NOT EXISTS idx_evidence_runs_parent ON evidence_runs(parent_run_id) WHERE parent_run_id IS NOT NULL;
DROP INDEX IF EXISTS uq_evidence_continuation_input;
CREATE UNIQUE INDEX IF NOT EXISTS uq_evidence_continuation_parent ON evidence_runs(parent_run_id)
    WHERE parent_run_id IS NOT NULL;
ALTER TABLE evidence_runs DROP CONSTRAINT IF EXISTS evidence_run_context_bounded;
ALTER TABLE evidence_runs ADD CONSTRAINT evidence_run_context_bounded
    CHECK (context IS NULL OR (jsonb_typeof(context)='object' AND octet_length(context::text) <= 32768));
ALTER TABLE evidence_runs DROP CONSTRAINT IF EXISTS evidence_run_attempts_bounded;
ALTER TABLE evidence_runs ADD CONSTRAINT evidence_run_attempts_bounded
    CHECK (attempts IS NULL OR (jsonb_typeof(attempts)='object' AND octet_length(attempts::text) <= 2048));
