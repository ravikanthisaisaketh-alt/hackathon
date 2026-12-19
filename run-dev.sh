#!/usr/bin/env bash
# Start API (:8000) and frontend (:5173). First run: seeds the DB (needs internet for Open-Meteo, ~5 min).
set -euo pipefail
cd "$(dirname "$0")"
[ -d backend/.venv ] || { python3.12 -m venv backend/.venv && backend/.venv/bin/pip install -q -r backend/requirements.txt; }
[ -d frontend/node_modules ] || (cd frontend && npm install)
[ -f backend/data/ews.db ] || (cd backend && .venv/bin/python -m app.seed)
trap 'kill 0' EXIT
(cd backend && .venv/bin/uvicorn app.main:app --port 8000) &
(cd frontend && npm run dev -- --host 127.0.0.1) &
wait
