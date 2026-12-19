#!/usr/bin/env bash
# Demo mode: monsoon-dengue scenario with PRE-COMPUTED results (instant load, works offline).
# The scenario database is separate from the real one (backend/data/ews.db is never modified).
set -euo pipefail
cd "$(dirname "$0")"
[ -d backend/.venv ] || { python3.12 -m venv backend/.venv && backend/.venv/bin/pip install -q -r backend/requirements.txt; }
[ -d frontend/node_modules ] || (cd frontend && npm install)
[ -f backend/data/ews.db ] || (cd backend && .venv/bin/python -m app.seed)
[ -f backend/data/demo.db ] || (cd backend && .venv/bin/python -m app.demo_scenario)
trap 'kill 0' EXIT
# scheduler off: a live weather refresh must not overwrite the scenario's simulated weather
(cd backend && EWS_DATABASE_URL="sqlite:///$PWD/data/demo.db" EWS_SCHEDULER_ENABLED=false .venv/bin/uvicorn app.main:app --port 8000) &
# Serve the PRODUCTION build: it registers the service worker that lets /field work with no connection (the dev server cannot).
(cd frontend && npm run build >/dev/null && npx vite preview --host 127.0.0.1 --port 5173 --strictPort) &
wait
