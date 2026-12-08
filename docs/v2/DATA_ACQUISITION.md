# Regulatory and reference data handover

The codebase contains **2,255** bundled `indian_drugs` rows and **87** brand mappings in `backend/data/cdsco_registry.db`. Their current independent review, licensing, completeness and freshness are unestablished; the resolver labels them unreviewed candidates. No regulator PDF, WHO alert, or policy text was downloaded or approved during this milestone. No current no-alert or legal-compliance conclusion is supported by these counts.

## Official entry points

- CDSCO [Alerts](https://cdsco.gov.in/opencms/opencms/en/Notifications/Alerts/) and [NSQ Alerts](https://cdsco.gov.in/opencms/opencms/en/Notifications/nsq-drugs/): obtain the exact PDF for each month and distinguish central NSQ, state NSQ and spurious lists. Preserve the article URL, PDF URL and any correction notice.
- WHO [medical product alerts](https://www.who.int/teams/regulation-prequalification/incidents-and-SF/substandard-and-falsified-medical-products): retain each alert's published classification and jurisdiction. The current local parser targets CDSCO table PDFs and reviewed CSV; WHO layouts require a source-specific parser or manual reviewed CSV.

These are discovery pages, not a declaration that their complete contents have been ingested. Check redistribution terms for every document and reference dataset before bundling it. Do not import private commercial catalogs without permission.

On 2026-12-08 the official CDSCO alert index exposed a [June 2025 NSQ PDF](https://cdsco.gov.in/opencms/resources/UploadCDSCOWeb/2018/UploadAlertsFiles/CDSCO%20NSQ%20june25.pdf). A single bounded retrieval attempt from this environment failed with `URLError: [Errno -3] Temporary failure in name resolution`. No official bytes were obtained. Confirm the PDF and its publication metadata from the CDSCO site before import; this URL is a candidate source, not an ingested record.

## Local import

Place genuine downloaded files under an operator-controlled directory such as `source_artifacts/cdsco/YYYY-MM/`. Keep original bytes. Use only PDF or UTF-8 CSV, at most 20 MB per file. For a CDSCO table PDF:

```sh
cd backend
./venv/bin/python -m scripts.ingest_regulatory_document \
  --file ../source_artifacts/cdsco/YYYY-MM/official.pdf \
  --source-url https://cdsco.gov.in/REPLACE-WITH-EXACT-PDF-URL \
  --source-id cdsco:nsq:YYYY-MM --month YYYY-MM \
  --store ../source_artifacts/review/regulatory.sqlite
```

The URL must be the actual official artifact location. The importer rejects non-allowlisted hosts, redirects, unsupported formats and oversized files. `--fetch` can replace `--file` when the exact official URL is reachable; it uses a 12-second timeout. A file's publication date is recorded only when separately established with `--publication-date`. Identical content under one source ID returns the existing revision; changed bytes create a linked revision. The original artifact is retained in the local SQLite store. For the specific candidate PDF above, replace the file path, URL, source ID and `--month 2025-06` only after downloading and checking the genuine PDF.

The PDF parser records page number, original row text and uncertainty notes. Extracted rows remain drafts. It is designed for CDSCO table layouts; scanned or changed layouts may need manual transcription and review. Extraction failures are reported, not published.

## Review and publication

Use an access-controlled local store and separate OS operator accounts. The CLI derives actor names from the OS account; its role argument is an operator workflow control, **not** a production remote authorization boundary. The authenticated `/api/v1/regulatory/admin` API derives actors and roles from verified JWTs, requires admin for ingestion and publication, and prevents the importing or reviewing actor from approving the same revision. Set `REGULATORY_STORE_PATH` to an operator-controlled SQLite file to enable this API. Direct file access and maintenance scripts remain privileged operational paths; PostgreSQL/PostgREST privilege tests remain release gates.

```sh
cd backend
./venv/bin/python -m scripts.review_regulatory_document --store ../source_artifacts/review/regulatory.sqlite --revision REVISION show
./venv/bin/python -m scripts.review_regulatory_document --store ../source_artifacts/review/regulatory.sqlite --revision REVISION review-row --row 1 --corrected-json reviewed-row.json
./venv/bin/python -m scripts.review_regulatory_document --store ../source_artifacts/review/regulatory.sqlite --revision REVISION submit
# A different operator account must approve:
./venv/bin/python -m scripts.review_regulatory_document --store ../source_artifacts/review/regulatory.sqlite --revision REVISION approve
./venv/bin/python -m scripts.review_regulatory_document --store ../source_artifacts/review/regulatory.sqlite --revision REVISION publish
```

Review **every** row against the original PDF, including category, medicine identity, manufacturer, batch, dates and source page. Clear `CHECK` notes only after resolving them. Corrections retain the original extracted JSON and an action record. Publication requires all rows to be reviewed and a distinct approver. Superseded revisions remain stored but are excluded from current matching. Configure `BATCH_ALERTS_DATA_PATH` to the reviewed SQLite store only after appropriate operational controls and validation; an empty path keeps alert coverage unavailable.

For the authenticated API, use separately issued bearer tokens with verified `admin` and `regulator` roles; never send actor or role names in the payload. An admin can stage a genuine artifact with `curl -X POST 'http://localhost:8000/api/v1/regulatory/admin/sources?source_id=cdsco:nsq:2025-06&source_url=OFFICIAL_PDF_URL&document_type=alert_pdf&month=2025-06' -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/pdf' --data-binary @official.pdf`. The response contains the immutable revision. A regulator reviews every draft with `PATCH /sources/{revision}/drafts/{row_number}` and submits with `POST /sources/{revision}/submit`; a **different admin who did not import or review it** approves and publishes with `POST /sources/{revision}/approve` and `/publish`. Policy PDFs can be staged with `document_type=policy_pdf` but require manually supplied, source-checked policy drafts before the same review sequence. Unreviewed policy JSON is not loaded in strict mode.

The reviewer workspace now discovers available revisions through the same authenticated role boundary. For a CLI or API client, list metadata using `curl -H "Authorization: Bearer $REGULATOR_TOKEN" 'http://localhost:8000/api/v1/regulatory/admin/sources?limit=20&offset=0'`; follow `next_offset` while `has_more` is true, or filter `source_id=`. Select the returned stable `revision` and then inspect `/sources/{revision}`. The inventory contains status, provenance, reporting period and draft/review counts, but no raw PDF bytes or individual drafts. It does **not** imply approval or complete source coverage. Ordinary users receive 403; unauthenticated callers receive 401.

Run `cd backend && ./venv/bin/python -m scripts.catalog_quality --out ../docs/v2/catalog_quality_2026-12-08.json` to reproduce the bundled-catalog report. The current bundle has 2,255 approval rows and 87 brand mappings; approval manufacturer, strength, form and release fields have **0** recorded values, and source review/freshness are unknown. These rows are candidate leads, not confirmed registrations. Run `./venv/bin/python -m eval.identity_challenge_v2 > ../docs/v2/identity_challenge_v2_2026-12-08.json` for the separate frozen **synthetic** benchmark. Its 22 evaluation cases contain no independently reviewed real references.

## Benchmark annotation

Add genuinely sourced, independently reviewed reference cases in a separate partition from synthetic challenges. Record source URL, artifact hash/revision, product identifier, ingredient-specific strengths, form, release type, manufacturer, jurisdiction, expected identity and reviewer. Include hard negatives and ambiguous labels. Freeze evaluation cases before changing thresholds; avoid near-duplicate products across development and evaluation partitions. The checked-in comparison is a synthetic engineering benchmark and does not measure real-world verification accuracy.

## Remaining inputs

Genuine current regulator documents, independently reviewed rows and source coverage attestations, official policy text with operative dates, legitimate reference licensing, and representative labeled identity cases are required before production regulatory or performance claims. PostgreSQL migrations, service-role permissions, concurrent publication, and PostgREST authorization still require disposable integration validation.

On a host that permits disposable PostgreSQL sockets, run `cd backend && ./venv/bin/python scripts/run_sandbox_pytest.py -o addopts='' -q -p no:cacheprovider tests/test_postgres_migration.py tests/test_zz_schema_contract.py tests/test_phase8_migration.py`. Then exercise the configured PostgREST instance with separate ordinary, regulator and admin JWTs against a disposable schema, including direct table access, review transitions, self approval, concurrent publication and service-role bypass. The current sandbox cannot run that endpoint gate; standalone `test_phase8_migration.py` validates SQL constraints and RLS enablement, not PostgREST authorization.

Phase 10 adds the owner/clinic/time/ID history keyset index without rewriting evidence. Run `cd backend && ./venv/bin/python scripts/run_sandbox_pytest.py -o addopts='' -q -p no:cacheprovider tests/test_phase10_migration.py` for disposable standalone PostgreSQL application and reapplication. This does not replace socket-based PostgREST pagination and owner-isolation acceptance.

For the **socket-dependent disposable PostgreSQL** gate on a normal authorized host, run:

```bash
cd backend
./venv/bin/python scripts/run_sandbox_pytest.py -o addopts='' -q -p no:cacheprovider \
  tests/test_postgres_migration.py tests/test_zz_schema_contract.py \
  tests/test_phase8_migration.py tests/test_phase9_migration.py tests/test_phase10_migration.py
```

For a **disposable local PostgREST** role/uniqueness smoke check, provision the migrated schema and separate anon, authenticated and service-role JWTs first. The following guard refuses a non-loopback URL; never point it at shared Supabase. It checks direct table privilege denial and concurrent duplicate insertion. Inspect every HTTP status rather than assuming success from process exit:

```bash
export PT_TEST_POSTGREST_URL=http://127.0.0.1:3000
export PT_ANON_JWT='DISPOSABLE_ANON_JWT' PT_USER_JWT='DISPOSABLE_USER_JWT' PT_SERVICE_JWT='DISPOSABLE_SERVICE_JWT'
case "$PT_TEST_POSTGREST_URL" in http://127.0.0.1:*|http://localhost:*) ;; *) echo 'Disposable loopback PostgREST only' >&2; exit 2 ;; esac
for token in "$PT_ANON_JWT" "$PT_USER_JWT" "$PT_SERVICE_JWT"; do
  curl --silent --show-error --output /dev/null --write-out 'direct evidence_runs SELECT HTTP %{http_code}\n' \
    -H "Authorization: Bearer $token" "$PT_TEST_POSTGREST_URL/evidence_runs?select=id&limit=1"
done
python3 -c 'import json,uuid; print(json.dumps({"id":str(uuid.uuid4()),"user_id":"disposable-owner","schema_version":"test","policy_version":"test","observations":[],"decision":{},"assessment":{}}))' > /tmp/pt-disposable-evidence.json
seq 1 8 | xargs -P 8 -I '{}' curl --silent --show-error --output /dev/null \
  --write-out 'concurrent INSERT HTTP %{http_code}\n' -X POST \
  -H "Authorization: Bearer $PT_SERVICE_JWT" -H 'Content-Type: application/json' \
  -d @/tmp/pt-disposable-evidence.json "$PT_TEST_POSTGREST_URL/evidence_runs"
rm /tmp/pt-disposable-evidence.json
```

Expected direct SELECT: anon/authenticated denied, service role allowed. Expected duplicate insertion: exactly one success and seven uniqueness conflicts. These commands are **prepared, not executed** in this sandbox. They do not by themselves establish full PostgREST authorization, owner isolation, publication role separation or transaction behavior: use disposable ordinary/regulator/admin identities through the application API to test history, evidence retrieval, source discovery, self-approval rejection, publication, continuation races and rollback before release. Record the PostgREST version, schema/migration versions, JWT role configuration, responses and database state. Supabase service-role access can bypass RLS, so application-level owner checks must be tested independently.

## Packaging-image evaluation handover

The checked-in Milestone 3 image challenge is entirely synthetic text rendering. To evaluate actual OCR, collect lawfully obtained, consented package photographs with a documented source, jurisdiction, capture date, device and resolution. Remove or restrict unrelated personal information and retain the original bytes in access-controlled storage outside Git. Independently annotate original text, brand, ingredient-specific strengths, formulation, manufacturer, batch, manufacturing and expiry dates, and visible panel/region; mark unreadable fields as such. Include clean, blur, glare, rotation, crop, foil, low-resolution and conflicting-panel examples. Separate products or near-duplicate packages across development and frozen evaluation partitions. Preserve annotation reviewer and adjudication status without inventing approvals.

Run the synthetic engineering checks with `cd backend && ./venv/bin/python -m eval.multimodal_synthetic > ../docs/v2/multimodal_synthetic_v1_2026-12-08.json` (requires local `/usr/bin/tesseract` and English language data), then `./venv/bin/python -m eval.recovery_simulation > ../docs/v2/recovery_simulation_v1_2026-12-08.json`. These scripts do **not** ingest or measure genuine photos. The production browser Tesseract.js pipeline must be evaluated separately on the same eligible cases before any real-image accuracy claim. For disposable PostgreSQL continuation checks, run `./venv/bin/python scripts/run_sandbox_pytest.py -o addopts='' -q -p no:cacheprovider tests/test_phase9_migration.py` after Phase 7 and Phase 9; full socket/PostgREST tests remain a release gate.

### Separate Milestone 3 challenge and browser acceptance

The frozen seven-image benchmark above is unchanged. To reproduce the separate, synthetic 12-case challenge with the locally bundled Tesseract.js Node worker (not a browser), use a writable directory and these commands:

```sh
cd backend
./venv/bin/python -m eval.multimodal_challenge_v2 /tmp/pt-m3-challenge-v2
cd ../frontend
node scripts/eval_ocr_worker.mjs /tmp/pt-m3-challenge-v2/manifest.json > /tmp/pt-m3-ocr-worker.json
cd ../backend
./venv/bin/python -m eval.score_multimodal_challenge_v2 /tmp/pt-m3-challenge-v2/manifest.json /tmp/pt-m3-ocr-worker.json > /tmp/pt-m3-ocr-scored.json
./venv/bin/python -m eval.recovery_challenge_v2 > /tmp/pt-m3-recovery.json
```

Store the raw worker and scored outputs with the run date, language-asset hash and engine version. The bundled English asset and license notices are in `frontend/public/ocr/`. Do not combine Node-worker measurements with the system-Tesseract or actual-browser measurements. The current environment could run the Node worker but not the browser: browser access host unavailable, Chromium crashpad socket denied, and Vite localhost bind denied.

On a host that permits localhost and browser automation, run `cd frontend && npm run dev -- --host 127.0.0.1`, open the scan page in a real browser, and inspect network requests while submitting a consented image. Verify `ocr/worker.min.js`, `ocr/tesseract-core-lstm.wasm.js`, `ocr/tesseract-core-lstm.wasm`, and `ocr/eng.traineddata.gz` load from the application's own origin, including offline after service-worker installation. Measure actual browser OCR on the same frozen images; test initial image and barcode verification, quality guidance, an additional image, linked decision retrieval, cancellation, duplicate/conflicting submissions, persistence failure, and unauthorized continuation using disposable mocked backend data. Record browser/version, screenshots, network trace, field outputs, errors, timing and mobile viewport results. Do not claim the Node worker run satisfies this gate.

For a genuine-image set, annotate each field as visible and readable, visible but ambiguous, absent, or outside the photographed panel. Record the original text span, optional region coordinates only when actually annotated, source/consent, storage owner, collection date, image hash, reviewer and adjudication status. Keep original photos in controlled storage outside Git; remove unrelated personal or environmental content. Define image retention and deletion under that storage's access policy before collecting photos. The application currently does not durably retain raw submitted images, so an image hash in an evidence run cannot be used to re-inspect the photo.

## Supplied May 2025 state NSQ artifact

The user-supplied `STATE NSQ MAY-2025.pdf` is the first staged source artifact. From `backend/`, its local review store is `data/pdfs/state_nsq_may_2025.review.sqlite`; source revision is `cdsco:state-nsq:2025-05:86f85691de1bcac9`. The 128 numbered entries are **drafts**, with zero approved or published rows. The original PDF is stored byte-for-byte in that private SQLite store. Keep the PDF and review store under access-controlled storage; the local store is not an authenticated remote administration endpoint.

To inspect the drafts without changing state:

```bash
cd backend
./venv/bin/python -m scripts.review_regulatory_document \
  --store data/pdfs/state_nsq_may_2025.review.sqlite \
  --revision cdsco:state-nsq:2025-05:86f85691de1bcac9 show
```

Compare **every** entry, especially 52/58 (repeated product and batch), 57 (blank expiry), and 101–105 (one batch across five products), with the original PDF. Resolve spacing and date-format differences without changing the original source artifact or its raw extracted fields. Page 19 states that multiple jurisdictions did not submit May 2025 data; this is not a complete nationwide alert search. A separate human reviewer and approver are required before any publication. Direct official-server byte comparison remains open because this environment could not resolve `cdsco.gov.in`.

The May 2025 state-laboratory source remains `EXTRACTED_DRAFT` (128 rows, zero independently reviewed or published). Historical replay and current-source reassessment intentionally exclude these drafts from eligible regulatory findings. The original PDF and SHA-256 remain in the private review store; page 19's incomplete reporting limits negative coverage claims. After genuine independent review, use the existing row-review, submit, separate approval and publication CLI workflow; no automated replay or bundle operation performs those transitions.
