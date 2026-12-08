# API changes (v1, additive unless noted)

**Additive response fields on `/verify/barcode` and `/verify/image`:** `recall_status` (`active|none_found|inconclusive`), `verdict_reasons`, `audit_status`, `pack_check`, `batch_alerts`, `lasa`, `name_match_approximate`, `safety_notice`. `has_recall` remains boolean and is `true` when recall status is not `none_found` (unchanged semantics for inconclusive).

**Additive request field:** `printed` on `/verify/barcode` (printed batch/expiry for Pack Check).

**Pharmacy listings:** `trust_score` is now a community rating (Bayesian average of stars) or `null`; new fields `average_rating`, `review_count`, `rating_status`, `listing_status`, `source`. Clients must handle `null` (previously a default such as 100 or 50 could appear).

**New endpoints:** `/ready`, `/safety/pack-check`, `/safety/batch-alerts`, `/safety/batch-alerts/coverage`, `/safety/lasa-check`.

**Behaviour changes (security fixes, intentionally breaking for unauthorised callers):**
* Auth now required: `/verify/offline-sync`, `/verify/batch-audit`, `/verify/history` (scoped), `/refill/schedule` (scoped), pharmacy register/claim/review; roles required for `/pharmacies/{id}/verify-claim` (regulator), inventory (verified claimant), `/clinic/create` (admin), `/audit/verify` and `/audit/log` (auditor/regulator).
* `/clinic/login` expects `{email, password}`; its token includes `sub`, `role`, `clinic_id`.
* `/push/notify-refill` reads `X-Cron-Secret` header (query parameter removed).
* `/verify/batch`: anonymous ≤10 items; summary adds `processed`, `flagged_count`, `error_count`.
* Verdict semantics: see ADR-0004.

### Verification evidence persistence

Barcode and image responses and successful batch items include an assessment, a deterministic evidence decision, and an evidence persistence status. The legacy verification ID remains available for correlation. Only a successfully recorded run for an authenticated caller includes an `evidence_reference` for retrieval.

`GET /api/v1/verify/evidence/{verification_id}` checks the authenticated user and clinic against the stored run. It returns the stored observations, assessment, decision, and schema and policy versions. Unknown or out-of-scope runs return 404, malformed references return 400, and unavailable storage returns 503. Source revision is null when a provider supplies none. A serialized identifier response has no bearing on the physical authenticity or chemical quality fields.

# Milestone 3 additive image evidence fields and continuation

`POST /api/v1/verify/image` now rejects decodable-base64 payloads that are not supported JPEG, PNG or WebP images (`422`). Its existing response fields remain; `image_quality` reports image usability and `recovery_plan` suggests deterministic next steps. Barcode verification also adds `recovery_plan`. These are not authenticity or clinical-safety scores.

An authenticated owner can call `POST /api/v1/verify/evidence/{verification_id}/continue` with `{ "operation_id": "UUID", "image": "base64 or data URL", "extracted_text": "optional client text", "action_id": "capture_strength_panel" }`. The response is a new persisted evidence envelope with `id`, `parent_run_id`, `observations`, `decision`, `assessment`, `attempts`, `context.image_quality`, `context.identity_resolution` and `context.recovery_plan`. The previous run remains retrievable. The same image and content under the same parent returns the same child; conflicting text for that image returns `409`. Unauthenticated requests return `401`, other owners receive `404`, invalid images return `422`, and unavailable storage returns `503`. Sessions older than seven days or with unknown age cannot continue. Raw image bytes are not stored in the evidence envelope; its SHA-256 hash is.

`POST /api/v1/verify/image` accepts additive `allow_external_vision` (default `false`). Only an explicit `true` invokes the configured remote vision provider; client-supplied text otherwise remains user-provided evidence. Image usability warnings preserve extracted observations as uncertain evidence and exclude them from automatic identity resolution. They do not delete readable text or establish physical authenticity. Continuations form one linear chain: a parent can have one child, enforced by a storage unique index. An identical retry returns that child; a different concurrent or later child receives `409`.

### Milestone 4 investigation and offline bundle API

Authenticated, owner-scoped `/api/v1/investigation` endpoints add `/history` (limit 1–50), `/runs/{id}/lineage`, `/runs/{id}/replay`, `/runs/{id}/reassess?as_of=YYYY-MM-DD`, `/runs/{id}/compare/{other_id}`, `/runs/{id}/counterfactual` and `/runs/{id}/report`. The counterfactual request is `{ "as_of": "YYYY-MM-DD", "edits": [{ "evidence_id": "...", "normalized_value": "..." }] }`; its result is hypothetical and never persisted. Historical replay covers recorded deterministic-rule observations only. Missing historical inputs are explicitly partial; current-rule reassessment never silently fetches new external data.

`POST /api/v1/investigation/reports/verify` checks a bounded portable report and returns digest, signature and signer-trust status without revealing its contents in the response. Signed export requires operator-configured Ed25519 keys; absence is reported. Authenticated `/bundles/manifest` and `/bundles/active` expose the explicitly limited active bundle, if configured. `POST /bundles/activate` requires a server-authenticated admin and a trusted, valid, non-expired, monotonic bundle. See [Replay and bundles](v2/REPLAY_AND_BUNDLES.md) for formats, exact semantics and release limits.
