-- Phase 10: stable owner-scoped keyset pagination for evidence history.
-- No evidence rows are rewritten; the API still checks authenticated ownership.
CREATE INDEX IF NOT EXISTS idx_evidence_runs_owner_history
    ON evidence_runs (user_id, clinic_id, created_at DESC, id DESC);
