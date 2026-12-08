# Replay, portable reports and offline bundles (backend contract v1)

## Replay scope

New evidence envelopes store `context.replay`: deterministic rule policy version, evaluation date, required fields, observed source revisions, resolver/recovery versions, catalog digests and sanitized source coverage. Barcode, image and continuation runs also store bounded captured identity fields, a consulted candidate-product snapshot and versioned assessment mapping inputs. The catalog's version identifier now contains its full SHA-256 digest. The envelope has a 256 KB limit; candidate snapshots are capped at 20 records and 4 KB each. `GET /api/v1/investigation/runs/{id}/replay` reports a top-level deterministic-rule result (`reproduced`, `diverged` or `partial`) plus `stages` for recorded decision inspection, candidate ranking, full-corpus candidate retrieval, regulatory matching, assessment and adaptive recovery. Candidate ranking is replayed only when the recorded resolver version is available and the captured inputs and candidates exist. The assessment stage reruns the versioned mapping from **recorded** registry, package, regulator and serial outcomes; it does not call the original providers. A recorded published regulatory revision can be matched again from the operator-controlled immutable revision store, including a subsequently superseded revision. Draft and never-published revisions cannot be replayed as regulator findings. Missing historical inputs are shown as stage-level `unavailable` results. Full-corpus retrieval, historical source coverage, OCR, external providers and adaptive recovery are **not** fully reconstructed. Image hashes cannot reconstruct unretained photographs. A top-level `reproduced` result does not imply complete verification replay.

`GET /runs/{id}/reassess?as_of=YYYY-MM-DD` retains its compatible rule-only response. Add `include_sources=true` to consult the configured local reference catalog and eligible **published** regulatory revision store without network requests or mutation of the original run. Optional `source_revision=` selects one eligible published revision; an unavailable or draft selection returns an explicit limitation. The response separates `original_assessment`, `reassessed_assessment`, original/current source revisions, candidate-only reference status, regulatory coverage, newly evaluated source observations and `reassessed_decision`. A published match can add a regulator finding referencing an actual revision; absence of a match remains `unavailable` because record presence does not establish complete/current coverage. Catalog-only identities remain leads. Reviewed policy applicability and original registry/provider outcomes are not reconstructed, so the result is scoped reassessment rather than complete current verification. `POST /runs/{id}/counterfactual` accepts up to 16 edits to existing evidence identifiers, downgrades edited observations to hypothetical user evidence, and never writes a run. `GET /runs/{id}/compare/{other_id}` and `/lineage` report stable input changes; `attribution=combined_changes` prevents a multi-input change from appearing as a single proven cause. Lineage is owner/clinic scoped, single-child, and bounded to four runs. All operations require authentication and owner access; history uses pages of at most 50 runs.

## Portable report canonicalization and signing

`pt-cjson-1` takes a JSON object, normalizes all strings and keys to Unicode NFC, rejects keys that collide after normalization, sorts object keys lexicographically, preserves array order, accepts `null`, booleans and arbitrary-size integer values, and **rejects floating-point values**. It emits UTF-8 JSON with no optional whitespace (`ensure_ascii=False`, separators `,` and `:`). Dates and timestamps in reports are recorded ISO strings and remain byte-significant; the canonicalizer does not silently change their timezone. The vector `{"z":"e\u0301","a":1}` produces UTF-8 `{"a":1,"z":"é"}`. SHA-256 over those bytes is the content digest. The original source artifact hash, image hash, report digest and signature are distinct.

`GET /api/v1/investigation/runs/{id}/report` exports owner-scoped `pt-evidence-report-1` JSON. It includes observations, decision, assessment, provenance, source revisions when known, bounded recorded identity inputs/candidates, and stage-level replay status, with no owner identifiers, private storage paths, tokens, private keys or raw photographs. The portable report computes its replay-stage description without reading an operator source store, so its signed bytes do not depend on the verifier's local database. Report creation rejects missing finding references and any assertion that physical authenticity or chemical quality was established. Without configured signing, `signing_status=unavailable` and `signature=null` are explicit. The additional replay fields are additive within the existing report format; old reports remain verifiable by their original digest/signature.

When `PHARMATRACE_REPORT_SIGNING_KEY_B64` contains an operator-provided base64 Ed25519 32-byte seed and `PHARMATRACE_REPORT_KEY_ID` is set, the export signs canonical `{format,key_id,signed_at,content_digest}`. The public key is included for independent mathematical verification; it is **not automatically trusted**. Configure `PHARMATRACE_REPORT_TRUSTED_KEYS_JSON` as a key-ID-to-base64-public-key map and `PHARMATRACE_REPORT_REVOKED_KEYS` as comma-separated IDs. Verification distinguishes trusted signature, valid untrusted signer, revoked signer, invalid signature, modified report, unsigned report, malformed report and unsupported format. Keys are never generated automatically in production or returned privately by an API.

`POST /api/v1/investigation/reports/verify` returns only verification status. For offline independent checking, run `cd backend && ./venv/bin/python -m scripts.verify_evidence_report report.json trusted-keys.json`. It exits zero only for a valid signature from the configured trusted public key. To test signing, generate a disposable Ed25519 key in a private temporary directory outside Git, set the two signing environment variables for a local backend, export an owned report, and place only the public key in `trusted-keys.json`. Do not reuse a test key in production. Production key custody and rotation require an operator-controlled secret system.

For a reproducible **disposable signing test**, start from `backend/` and use an owned persisted run in a local test backend. The test key never belongs in the repository:

```bash
PT_SIGN_DIR=$(mktemp -d /tmp/pt-report-sign.XXXXXX)
chmod 700 "$PT_SIGN_DIR"
PT_SIGN_DIR="$PT_SIGN_DIR" ./venv/bin/python - <<'PY'
import base64, json, os
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
directory = Path(os.environ['PT_SIGN_DIR'])
seed = os.urandom(32)
key = Ed25519PrivateKey.from_private_bytes(seed)
(directory / 'seed.b64').write_text(base64.b64encode(seed).decode())
(directory / 'trust.json').write_text(json.dumps({'disposable-report-key': base64.b64encode(
    key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()}))
(directory / 'seed.b64').chmod(0o600)
PY
export PHARMATRACE_REPORT_SIGNING_KEY_B64="$(cat "$PT_SIGN_DIR/seed.b64")"
export PHARMATRACE_REPORT_KEY_ID=disposable-report-key
# Start a disposable local backend with these environment variables, then use its owned run:
curl --fail --silent --show-error -H "Authorization: Bearer $PT_OWNER_JWT" \
  "http://127.0.0.1:8000/api/v1/investigation/runs/$PT_OWNED_RUN_ID/report" > "$PT_SIGN_DIR/report.json"
./venv/bin/python -m scripts.verify_evidence_report "$PT_SIGN_DIR/report.json" "$PT_SIGN_DIR/trust.json"
unset PHARMATRACE_REPORT_SIGNING_KEY_B64 PHARMATRACE_REPORT_KEY_ID
```

The server must be started **after** setting the two signing variables. `PT_OWNER_JWT` and `PT_OWNED_RUN_ID` must refer to a disposable authenticated owner and an existing run. Remove the temporary seed and report after the test. This is a prepared command, not evidence that a configured production signer exists.

`GET /api/v1/investigation/history?limit=20&cursor=...` returns `{runs,next_cursor,has_more}`. Page size is 1–50; order is `(created_at DESC,id DESC)` and the opaque HMAC cursor binds timestamp, run ID, authenticated owner and clinic. Newer runs inserted between requests do not shift older pages. The service role still applies the owner and clinic filter explicitly. The browser history screen loads older pages on demand. `GET /api/v1/regulatory/admin/sources?limit=20&offset=0&source_id=...` is restricted to regulator/admin actors and returns revision metadata, reporting periods, draft and reviewed-correction counts, state and provenance without PDF bytes or draft-row details. `/sources/{revision}` opens a selected review revision. Inventory offset pages can shift if simultaneous imports occur; select a revision by its stable ID for review.

## Offline bundle and activation

`pt-offline-bundle-1` is bounded JSON: maximum 2 MB canonical content, 1,000 eligible regulator records, 1,000 candidate leads and 100 reviewed policies. Regulator records require `reviewed`, `published`, `dataset=regulator`, source ID and source revision, and must not be superseded. Candidate references are always labeled `candidate_only`; they cannot establish registration. Policies require reviewed/published regulator provenance and a source revision. A source-coverage entry must explicitly attest reviewed, complete and current scope, source ID/revision, jurisdiction and source-as-of date before the bundle can be called `valid_scoped`. Record presence alone never establishes coverage.

The bundle digest covers canonical content. An optional Ed25519 signature is domain-separated from report signing and verified against the configured trust store. `validate_bundle` classifies invalid, incompatible, unsigned, untrusted, expired, partially covered, unknown freshness, clock uncertainty and valid scoped states using an explicit reference time. Stale positive matches remain historical evidence; a no-match outside reviewed current scope yields **no current negative conclusion**. User-controlled device time is not treated as trusted time.

`PHARMATRACE_BUNDLE_DIR` configures a fixed local bundle store. Only authenticated admins may call `POST /api/v1/investigation/bundles/activate`; authenticated users may read `/bundles/manifest` and `/bundles/active`. Activation validates signature and digest, rejects expired/incompatible/untrusted content and sequence rollback, uses a file lock and atomic replacement, and retains the previous bundle. An invalid update leaves the active bundle intact. There are currently **zero** genuinely reviewed regulatory records in a production offline bundle.

The browser can explicitly install the authenticated `/bundles/active` response into IndexedDB after independently checking canonical SHA-256 content, Ed25519 signature, configured public-key trust, eligibility, expiry and sequence rollback. Configure **public** keys at build time with `VITE_OFFLINE_TRUSTED_KEYS_JSON`, a JSON mapping of key IDs to base64 raw Ed25519 public keys. A bundle-supplied key alone is never trusted. Without configured keys, installation is disabled. The active and previous bundles are written in one IndexedDB transaction; an interrupted or invalid update cannot replace the active entry. Stored content is revalidated when displayed. Browser device time is not an authoritative freshness clock. This feature provides local artifact integrity and scope inspection **only**; no offline pharmaceutical verification or browser service-worker activation is claimed. Sign-out deletes the local bundle database; failure is shown to the user. Actual browser execution remains open.

To construct a bundle from the existing **published revision store**, create an explicit coverage JSON file (use `[]` if no reviewed coverage attestation exists) and run:

```sh
cd backend
./venv/bin/python -m scripts.create_offline_bundle \
  --store /operator/review/regulatory.sqlite --bundle-id OPERATOR-CHOSEN-ID \
  --sequence 1 --created-at 2026-12-08T00:00:00+00:00 \
  --expires-at 2026-12-09T00:00:00+00:00 --jurisdiction IN \
  --coverage-json /operator/review/coverage.json --output /operator/review/bundle.json
```

Supply actual creation/expiry timestamps and an operator-controlled sequence; the dates above only illustrate the required format and must not be reused as current data. The CLI reads only eligible published alert/policy revisions, emits actual record counts, and does not invent source coverage or product identifiers. Configure signing key variables in the operator environment; an unsigned output cannot be activated through the API. Review the output and validate it against a public-key trust file before an authenticated admin posts the bytes to `/api/v1/investigation/bundles/activate`. The source revision store and coverage attestation need independent operational controls.

To validate an operator-supplied bundle without activation, run `cd backend && ./venv/bin/python -m scripts.validate_offline_bundle bundle.json trusted-keys.json 2026-12-08T00:00:00+00:00`. Exit zero means only `valid_scoped` under that explicit time; partial or expired status exits nonzero. Use `./venv/bin/python -m eval.milestone4_engineering > ../docs/v2/milestone4_engineering_2026-12-08.json` for the frozen **synthetic engineering** scenarios. No genuine medicine or user data are in that benchmark.

For the separate stage-replay challenge, run `cd backend && ./venv/bin/python -m eval.milestone4_stage_engineering > ../docs/v2/milestone4_stage_engineering_2026-12-08.json` on a normal local host. In this restricted sandbox, that direct command stalled because asyncio self-pipe socket writes are denied; the run used the repository's **test-only** `PipePolicy` before importing and calling `eval.milestone4_stage_engineering.run()`. It does not change production asyncio behavior. The JSON reports each synthetic case, expected and actual outcome, and in-process latency.

## Open gates

Full replay still requires retained historical provider outputs, complete reference-corpus snapshots, applicable policy binaries and coverage attestations. The supplied May 2025 CDSCO state-lab PDF is a preserved **draft** source: 128 extracted rows, zero reviewed, zero approved, zero published. It cannot enter current-source reassessment or offline authoritative bundles. Browser OCR, guided acquisition, service-worker activation and offline-browser behavior remain unexecuted due the prior browser/socket restrictions. Full PostgreSQL/PostgREST owner, service-role and concurrency validation, reviewed current regulator artifacts/policies, representative identity/image evaluation and external clinical/regulatory review remain production release gates. A valid hash or signature never proves a physical medicine is genuine or chemically acceptable.
