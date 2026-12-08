# V2.1 browser privacy hardening

The published V2 browser report at `/tmp/pharmatrace-browser-acceptance.json` recorded 12 passing checks and one privacy failure. Browser Tesseract.js extracted brand, ingredient, strength, batch, expiry and manufacturer from a synthetic rendered-text fixture. The failure was caused by Google Fonts links in `frontend/index.html`; the original runner stopped before continuation, consent and offline OCR. Those workflows were not validated by that report.

The development branch `hardening/v2.1-browser-privacy` uses locally served Latin subsets of Noto Sans Regular and Bold. The included `frontend/public/fonts/NOTO-LICENSE.txt` records the SIL Open Font License 1.1 and attribution to Google. Other scripts retain platform font fallbacks. No external typography request is required. The map page still uses external Carto tiles when opened; that is a separate, functional network dependency.

The acceptance runner now marks unexecuted mandatory checks as failed, checks external requests after all workflows, and writes synthetic-fixture scan screenshots for mobile, tablet and desktop. It retains the existing consent, privacy, worker cleanup and authenticity wording checks. A default sandbox attempt denied localhost binding (`listen EPERM`); an authorized local execution then succeeded on port 4174. Chromium 158.0.8127.36 passed **33/33** checks with zero unexpected external requests and no page errors. The actual browser Tesseract.js path extracted brand, ingredient, strength, batch, expiry and manufacturer from the synthetic fixture both connected and disconnected after service-worker installation. The API responses were mocked; this is not full-stack backend acceptance.

The browser run exposed a first-use token migration defect: an IndexedDB `get` for a missing key returned the request object, which WebCrypto rejected as a key. Session initialization also needed a single in-flight migration to avoid duplicate key creation. The corrected flow enabled protected investigation pages. The run also exposed an offline navigation defect: the service worker cached assets but did not serve the application shell for `/scan`. A frontend-navigation-only fallback now serves the precached shell, excluding `/api/` and retaining private API responses as network-only.

On a normal authorized Linux host with Chromium, Playwright, frontend dependencies and a backend virtual environment installed, run the complete mocked-API browser workflow and genuine browser OCR check with:

```bash
cd /path/to/pharma_trace
PT_ACCEPT_PYTHON="$PWD/backend/venv/bin/python" \
PT_ACCEPT_OUT=/tmp/pharmatrace-v21-browser-acceptance.json \
PT_ACCEPT_SCREENSHOTS=/tmp/pharmatrace-v21-browser-screenshots \
bash frontend/scripts/run_browser_acceptance.sh
```

The command returns nonzero if any mandatory check fails or is skipped. The API calls in this runner are deterministic mocks. OCR, asset loading, service worker caching and page rendering execute in Chromium. The report and screenshots are written to the paths above. The executed run used `PT_ACCEPT_BASE=http://127.0.0.1:4174` and a build with the synthetic bundle's trusted public key. Separate full-stack backend integration remains necessary.

Measured production build before this change: main JavaScript 299.73 kB (95.01 kB gzip), Scanner 197.20 kB (67.78 kB gzip), service worker 16.87 kB (5.77 kB gzip), precache 52 entries (10685.81 KiB), build 3.88 s. Final clean-lockfile build: main 270.64 kB (86.32 kB gzip), Scanner 186.09 kB (64.02 kB gzip), service worker 17.30 kB (5.91 kB gzip), precache 54 entries (10733.02 KiB), build 4.24 s. The original baseline used an existing install rather than the final clean lockfile, so the JavaScript size difference must not be attributed solely to source optimization. The two offline-capable font assets add approximately 87 KiB. OCR assets account for most precache bytes and are retained for offline OCR. PDF and map code already load by route or dynamic import.

Online `npm audit` initially failed in the default sandbox but succeeded with authorized network access. The original lockfile yielded 20 advisories total, including three high production findings: transitive DOMPurify and React Router/React Router DOM. A targeted compatible lockfile update moved DOMPurify 3.4.16 to 3.5.1 and React Router packages 7.18.4 to 7.18.7. A clean `npm ci` succeeded. The final online `npm audit --omit=dev` returned zero production advisories. The full audit still reports 17 development-tool findings (four critical, two high, ten moderate, one low), primarily in Vitest, Vite and their transitive build dependencies. The reported Vitest UI and dev-server attack paths are not exposed by the deployed static frontend; they remain relevant if those tools are exposed during development. Some remediations require major upgrades, so this change leaves them for separately tested maintenance. No blanket `audit fix` or major upgrade was performed.

Actual validation: 49/49 frontend tests, zero lint warnings, production and service-worker builds, Chromium 33/33 browser checks. Screenshots: `/tmp/pharmatrace-v21-browser-screenshots/scan-{mobile,tablet,desktop}.png`. Browser rendering showed no horizontal overflow at 390, 768 or 1440 px; the scan screen remains visually consistent. The fixed mobile navigation and voice control occupy screen space, so further usability review with real users remains appropriate.

## V2.1 full-stack and database acceptance

The authorized local environment ran all 277 collected backend tests: **274 passed, three skipped** because the private May 2025 PDF is absent from the public checkout. Eleven PostgreSQL migration/concurrency tests passed using disposable `pgserver` databases. A Phase 7 fixture was corrected to grant test roles schema visibility before asserting table privileges. The LASA test now validates safe `not_checked` behavior without the deliberately excluded private registry; its populated-catalog assertion still runs when that dataset is lawfully installed.

`backend/scripts/accept_postgrest_disposable.py` starts uniquely named PostgreSQL 16 and PostgREST 12.2.3 containers, applies Phases 7–10 twice, checks anonymous/authenticated denial, service-role evidence insert/read, immutable ownership, duplicate and concurrent insert conflicts, and denial of direct regulatory-table access. It passed **8/8 recorded checks** and removes its containers/network on exit. This tests direct PostgREST roles for these tables; it does not establish all Supabase production policies or an application-to-PostgREST deployment.

`backend/scripts/run_fullstack_synthetic.py` runs the actual FastAPI app against disposable SQLite. Only external pharmaceutical provider functions are replaced with explicit unavailable responses; no reference or alert is fabricated. `backend/scripts/accept_fullstack_http.py` passed **25/25** real HTTP checks, including authentication, cross-owner and cross-clinic denial, barcode/image persistence, pagination, replay, current-source limitation, ephemeral Ed25519 signing/verification, tamper rejection, administration denial, continuation and concurrent sibling rejection. `frontend/scripts/fullstack_browser_acceptance.mjs` passed **9/9** checks using real Chromium, browser Tesseract.js, the Vite proxy, FastAPI and SQLite; its OCR-to-HTTP submission interval was **688 ms** for one synthetic image in the final wrapper run. This runner does not mock API responses, but the backend's external provider boundary is unavailable by design. The separate mocked-API browser suite remains 33/33.

Measured with one HTTP client, five warm-up health requests, synthetic unknown barcodes, local SQLite, unavailable external providers and no network concurrency: barcode verification n=20 p50/p95 **21.88/27.67 ms**; health n=30 **4.20/5.66 ms**; 10-row history page n=30 **6.01/7.00 ms**; historical replay n=30 **6.53/7.96 ms**; signed report n=30 **7.22/8.44 ms**. Catalog-absent lookup n=100 **0.05/0.14 ms**; it measures safe early abstention, not retrieval from a real corpus. Raw final results are in `/tmp/pharmatrace-v21-fullstack-final/{http,browser,performance}.json` and `/tmp/pharmatrace-v21-postgrest.json`. These local synthetic measurements do not establish production latency or clinical accuracy.

Reproduce in an authorized local environment after installing the documented backend/frontend dependencies, Playwright, Chromium and the local Docker images:

```bash
cd /path/to/pharma_trace/backend
./venv/bin/python -m pytest -q -rs -p no:cacheprovider tests
./venv/bin/python scripts/accept_postgrest_disposable.py
cd ..
PT_ACCEPT_PYTHON="$PWD/backend/venv/bin/python" \
PT_FULLSTACK_BACKEND_PORT=8011 PT_FULLSTACK_FRONTEND_PORT=5181 \
bash backend/scripts/run_fullstack_acceptance.sh
```

The demo JWT and ephemeral report signer exist solely in disposable test processes. No real regulatory record was approved or published. Production still requires representative lawful reference data, independent review, clinical/regulatory review, and deployment-specific Supabase/PostgREST authorization testing. Service-role database access bypasses RLS, so authenticated owner checks in FastAPI remain essential.

Publication review found and corrected a session race: sign-out could overlap legacy token migration and allow the migration to restore the token. A regression test covers sign-out with migration in flight. The full-stack browser runner now checks the replay HTTP payload and downloaded report contents, and fails for missing mandatory checks. Its disposable rerun passed 9/9 browser and 25/25 HTTP checks after that assertion change. The subsequent session change passed 49 frontend unit tests; deployment-specific browser session verification remains appropriate. The public package excludes private SQLite catalogs and the unreviewed May 2025 document.

Final publication-review rerun after the session-race correction: 49/49 frontend tests, zero lint warnings, production/service-worker builds, 274 passing backend tests with three private-PDF skips, 33/33 mocked-API Chromium checks, 25 real disposable-SQLite HTTP checks and 9/9 real FastAPI/SQLite Chromium checks. The 33-check browser report recorded zero unexpected external requests and no page errors. No deployment-specific PostgREST privileges or pharmaceutical real-world accuracy were inferred from these runs.
