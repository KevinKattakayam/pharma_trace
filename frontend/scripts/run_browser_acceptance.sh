#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
FIXTURE_DIR="${PT_ACCEPT_FIXTURE_DIR:-/tmp/pharmatrace-browser-fixtures}"
ACCEPT_OUT="${PT_ACCEPT_OUT:-/tmp/pharmatrace-browser-acceptance.json}"
PORT="${PT_ACCEPT_PORT:-4173}"

cd "$REPO_ROOT/backend"
ACCEPT_PYTHON="${PT_ACCEPT_PYTHON:-./venv/bin/python}"
"$ACCEPT_PYTHON" -m eval.multimodal_challenge_v2 "$FIXTURE_DIR" >/dev/null
"$ACCEPT_PYTHON" "$REPO_ROOT/frontend/scripts/make_browser_bundle_fixture.py" "$FIXTURE_DIR" >/dev/null

cd "$REPO_ROOT/frontend"
export VITE_OFFLINE_TRUSTED_KEYS_JSON="$(cat "$FIXTURE_DIR/trust.json")"
npm run build
npm run preview -- --host 127.0.0.1 --port "$PORT" --strictPort > /tmp/pharmatrace-browser-preview.log 2>&1 &
SERVER_PID=$!
trap 'kill "$SERVER_PID" 2>/dev/null || true; wait "$SERVER_PID" 2>/dev/null || true' EXIT

READY=0
for attempt in $(seq 1 30); do
  if curl --silent --fail "http://127.0.0.1:${PORT}/scan" >/dev/null; then
    READY=1
    break
  fi
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    cat /tmp/pharmatrace-browser-preview.log >&2
    exit 1
  fi
  sleep 1
done
if [[ "$READY" != 1 ]]; then
  cat /tmp/pharmatrace-browser-preview.log >&2
  echo 'Preview server did not start within 30 seconds' >&2
  exit 1
fi

PT_ACCEPT_BASE="http://127.0.0.1:${PORT}" \
PT_ACCEPT_FIXTURE="$FIXTURE_DIR/serif_clean-raw.png" \
PT_ACCEPT_OUT="$ACCEPT_OUT" \
PT_ACCEPT_BUNDLE_JSON="$FIXTURE_DIR/bundle.json" \
node scripts/browser_acceptance.mjs
