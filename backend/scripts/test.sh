#!/usr/bin/env bash
# Run one test layer or everything:   scripts/test.sh unit | integration | system | frontend | live | all
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
case "${1:-all}" in
  unit)        $PY -m pytest -m unit -q ;;
  integration) $PY -m pytest -m integration -q ;;
  system)      $PY -m pytest -m system -q ;;
  frontend)    (cd ../frontend && npx tsc -b && npm run lint --silent && npx vitest run) ;;
  live)        $PY scripts/e2e_flow.py "${2:-http://127.0.0.1:8000}" ;;     # against a RUNNING API (any database, incl. Neon)
  all)         $PY -m pytest -q && (cd ../frontend && npx tsc -b && npx vitest run) ;;
  *) echo "usage: $0 unit|integration|system|frontend|live [url]|all"; exit 2 ;;
esac
