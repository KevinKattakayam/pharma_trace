# PharmaTrace

PharmaTrace is a pharmaceutical evidence workspace for checking product identifiers, printed package claims, reference records and scoped regulatory information. It records what was observed, where it came from, what remains uncertain and why a verification decision changed. **No barcode, OCR result, registry match, valid serial, regulatory search or signed report establishes that a physical medicine is genuine or clinically safe.** Physical authenticity is `not_established`; chemical quality is `not_assessed`.

Its core engineering components are the typed Pharmaceutical Evidence Engine, deterministic contradiction rules, pharmaceutical-aware candidate resolution, Adaptive Evidence Recovery, versioned regulatory source review, supported historical replay, optionally signed reports and freshness-aware offline bundles. Each preserves provenance and explicit limits rather than producing an overall authenticity percentage.

## Application capabilities

| Workflow | Implemented behavior | Important limit |
| --- | --- | --- |
| Barcode and image verification | Parses supported identifiers; extracts printed fields using on-device Tesseract.js; evaluates typed observations and contradictions | OCR and user-supplied text remain uncertain; original photos are processed transiently |
| Medicine identity | Retrieves bounded candidates from an optional, lawfully supplied local catalog and available reference services; normalizes pharmaceutical fields; abstains on ambiguity and hard incompatibilities | The public source package excludes the private CDSCO database. Without it, local catalog lookup abstains; any operator-supplied catalog needs provenance and review. |
| Regulatory evidence | Imports official-source PDF/CSV artifacts as drafts, versions source snapshots, requires independent review and publication, matches product **and** batch | The supplied May 2025 State NSQ PDF has 128 drafts, **0 reviewed, 0 approved, 0 published**; incomplete source coverage cannot support a no-alert conclusion |
| Adaptive recovery | Requests a useful next observation, such as a strength, manufacturer or batch panel, and saves owner-scoped linked continuations | Additional photos cannot resolve unavailable authoritative sources or prove physical authenticity |
| Investigations | Owner-scoped paginated history, evidence and lineage inspection, historical replay limits, current-source reassessment and hypothetical comparisons | Raw photographs and unavailable historical providers cannot be replayed |
| Portable reports | Canonical SHA-256 digests and optional Ed25519 signatures, with configured signer trust checks | A valid signature protects report integrity, not truth or medicine safety |
| Offline bundles | Reviewed published records only, explicit coverage/freshness, signed server bundles and browser-side validation and installation | Browser installation is **not** offline regulatory verification; device time is not trusted time |

The professional React workspace includes barcode and photo acquisition, candidate comparison, evidence detail, guided continuation, batch processing, investigation tools, regulatory review for authorized roles and source availability. Backend authorization is authoritative; hiding a control in the UI is not access control.

## Local development

```bash
cp backend/.env.example backend/.env
docker compose up --build
# Or use the existing local Python environment:
cd backend && ./venv/bin/uvicorn main:app --reload
cd frontend && npm run dev
```

The API is documented at `http://127.0.0.1:8000/api/docs` when running locally. With no Supabase configuration, development uses SQLite. Staging and production require explicit secrets and the external database acceptance gates in [deployment guidance](docs/DEPLOYMENT.md). Do not apply migrations to a shared database for local testing.

The public source checkout omits both `backend/data/local_fallback.db` and `backend/data/cdsco_registry.db`. Local SQLite storage is created on first use; the private reference catalog is not required for startup. Follow [data acquisition](docs/v2/DATA_ACQUISITION.md) to supply lawful source artifacts and complete independent review. Do not treat missing catalog or regulatory records as a negative finding.

## Reproducible checks

```bash
cd backend
./venv/bin/python scripts/run_sandbox_pytest.py -o addopts='' -q -p no:cacheprovider \
  --ignore=tests/test_postgres_migration.py --ignore=tests/test_phase8_migration.py \
  --ignore=tests/test_phase9_migration.py --ignore=tests/test_zz_schema_contract.py tests
cd ../frontend
npm test && npm run lint && npm run build
```

The Python wrapper changes asyncio behavior **only in the test process** for environments that deny socketpair. The excluded PostgreSQL fixtures require disposable database sockets; they are open release checks. Run [browser acceptance](docs/v2/BROWSER_ACCEPTANCE.md) on an authorized host with Playwright and Chrome. Component tests and builds do not establish browser OCR, offline service-worker behavior or mobile visual acceptance.

V2.1 acceptance on 2026-12-08: **274 backend tests passed, three skipped** because the private May 2025 PDF is absent; **49 frontend tests passed**, lint had zero warnings, and production and service-worker builds passed. Eleven disposable PostgreSQL migration and concurrency tests passed. Eight direct-role disposable PostgREST checks passed; deployment-specific application privileges and Supabase policy configuration remain open. The mocked-API Chromium suite passed **33/33** including actual on-device OCR and offline shell behavior. A separate Chromium/Vite/FastAPI/disposable-SQLite suite passed **9/9** with real HTTP, while external pharmaceutical providers were explicitly unavailable; its companion HTTP checks passed **25/25**. See [V2.1 acceptance detail](docs/v2/V21_BROWSER_HARDENING.md).

## Engineering evidence and limitations

Frozen **synthetic** identity benchmark: B0 basic lookup 0.389 exact accuracy; B1 original offline fuzzy tier 0.444; P1 pharmaceutical-aware resolver 0.889, with correct-resolution coverage 0.611 and no observed false automatic merges in 18 cases. The B1 tier is not the full original network-dependent system. The seven-case **synthetic** system-Tesseract extraction comparison was E0 0.771, E1 preprocessing 0.857 and E2 global quality gating 0.714 exact field accuracy; the gating regression led to preserving uncertain fields. The later 12-case rendered-text challenge found blanket preprocessing increased incorrect accepted fields. A scripted 13-scenario adaptive-acquisition comparison resolved 0.385 with a fixed checklist versus 0.538 with the candidate-aware policy. These are engineering measurements, **not real-world pharmaceutical accuracy or measured user effort**. See the raw outputs and limitations in [the engineering log](docs/v2/ENGINEERING_LOG.md).

The supplied State NSQ May 2025 PDF was ingested byte-for-byte with SHA-256 `86f85691de1bcac94c6f2d88e570782f32419314f9ee80c0ff812ca353cc0a7d`. Its official-server byte equality was not established; none of its 128 draft entries has independent approval. There are no current reviewed nationwide regulatory coverage claims. See [data acquisition and review](docs/v2/DATA_ACQUISITION.md) and [replay and bundle contracts](docs/v2/REPLAY_AND_BUNDLES.md).

To reproduce the principal frozen engineering evaluations without overwriting checked-in results, run from `backend/`:

```bash
./venv/bin/python -m eval.identity_comparative > /tmp/pt-identity-comparative.json
./venv/bin/python -m eval.identity_challenge_v2 > /tmp/pt-identity-challenge-v2.json
./venv/bin/python -m eval.recovery_challenge_v2 > /tmp/pt-recovery-challenge-v2.json
./venv/bin/python -m eval.milestone4_engineering > /tmp/pt-replay-integrity-bundle.json
./venv/bin/python -m eval.milestone4_stage_engineering > /tmp/pt-stage-replay.json
```

The OCR worker challenge requires the additional fixture and scoring commands in [data acquisition](docs/v2/DATA_ACQUISITION.md). Actual browser OCR acceptance uses the separate [browser runner](docs/v2/BROWSER_ACCEPTANCE.md).

**Release gates:** deployment-specific PostgreSQL/PostgREST integration and privileges; current independently reviewed regulatory records and policy text; representative reviewed reference and genuine-image evaluation; external clinical and regulatory review. The browser checks use a synthetic packaging fixture and do not establish real-world OCR accuracy. This checkout is a locally validated development candidate, not a production or clinical service.

### Final acceptance checklist

- [x] Local source implementation, owner-scoped history pagination, authorized revision discovery and browser bundle validation logic.
- [x] Local backend and frontend regression suites, lint, build, standalone Phase 10 SQL and static security checks.
- [x] Chromium synthetic-fixture OCR, mocked workflows, offline shell and disposable-SQLite full-stack workflows; these do not replace genuine-image or production acceptance.
- [x] Focused disposable PostgreSQL and direct-role PostgREST checks.
- [ ] Deployment-specific PostgreSQL/PostgREST application authorization, full privileges and concurrency acceptance.
- [ ] Current genuine regulator artifacts, independently reviewed records and authoritative reviewed policy text.
- [ ] Representative independently reviewed reference and genuine-image evaluation, user study as appropriate, and external clinical/regulatory review.

MIT licensed application code. Third-party data and source documents retain their own terms; review provenance and redistribution permissions before use.
