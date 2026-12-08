#!/usr/bin/env bash
# Disposable real-HTTP and real-browser acceptance with explicit unavailable providers.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHON="${PT_ACCEPT_PYTHON:-$ROOT/backend/venv/bin/python}"
OUT="${PT_FULLSTACK_OUT_DIR:-/tmp/pharmatrace-v21-fullstack-results}"
TEST_DIR="$(mktemp -d /tmp/pharmatrace-v21-fullstack.XXXXXX)"
BACKEND_PORT="${PT_FULLSTACK_BACKEND_PORT:-8008}"
FRONTEND_PORT="${PT_FULLSTACK_FRONTEND_PORT:-5178}"
mkdir -p "$OUT"
cleanup() {
  kill "${FRONTEND_PID:-}" "${BACKEND_PID:-}" 2>/dev/null || true
  wait "${FRONTEND_PID:-}" "${BACKEND_PID:-}" 2>/dev/null || true
  rm -rf -- "$TEST_DIR"
}
trap cleanup EXIT

export PT_FULLSTACK_JWT_SECRET
PT_FULLSTACK_JWT_SECRET="$("$PYTHON" -c 'import secrets; print(secrets.token_urlsafe(48))')"
export JWT_SECRET="$PT_FULLSTACK_JWT_SECRET" HMAC_DAILY_SECRET="$PT_FULLSTACK_JWT_SECRET"
export ENVIRONMENT=test PT_ENABLE_DISPOSABLE_SIGNING=1
export PT_FULLSTACK_DB="$TEST_DIR/local.db" PT_FULLSTACK_PORT="$BACKEND_PORT"
export PT_FULLSTACK_BASE="http://127.0.0.1:$BACKEND_PORT"
export PT_FULLSTACK_FRONTEND="http://127.0.0.1:$FRONTEND_PORT"
export PT_FULLSTACK_BROWSER_OUT="$OUT/browser.json"

(cd "$ROOT/backend" && "$PYTHON" -m scripts.run_fullstack_synthetic) > "$OUT/backend.log" 2>&1 &
BACKEND_PID=$!
(cd "$ROOT/frontend" && PT_DEV_API_TARGET="$PT_FULLSTACK_BASE" npm run dev -- --host 127.0.0.1 --port "$FRONTEND_PORT" --strictPort) > "$OUT/frontend.log" 2>&1 &
FRONTEND_PID=$!
for attempt in $(seq 1 50); do
  if curl -fsS "$PT_FULLSTACK_BASE/api/v1/health" >/dev/null 2>&1 && curl -fsS "$PT_FULLSTACK_FRONTEND/scan" >/dev/null 2>&1; then
    break
  fi
  if ! kill -0 "$BACKEND_PID" 2>/dev/null || ! kill -0 "$FRONTEND_PID" 2>/dev/null; then
    tail -30 "$OUT/backend.log" "$OUT/frontend.log" >&2
    exit 1
  fi
  sleep .2
done
curl -fsS "$PT_FULLSTACK_BASE/api/v1/health" >/dev/null
curl -fsS "$PT_FULLSTACK_FRONTEND/scan" >/dev/null

(cd "$ROOT/backend" && "$PYTHON" -m scripts.accept_fullstack_http) > "$OUT/http.json"
(cd "$ROOT/backend" && "$PYTHON" -m scripts.measure_fullstack) > "$OUT/performance.json"
(cd "$ROOT/frontend" && node scripts/fullstack_browser_acceptance.mjs) > "$OUT/browser.log"
echo "Full-stack results: $OUT"
