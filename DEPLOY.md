# Deploying AP Health Watch

One container serves the API and the web app. You need: a PostgreSQL database (Neon), a signing secret, and (optionally) an AI key.

## 1. Database (Neon)
1. neon.tech → create a project → copy the **connection string** (`postgresql://…?sslmode=require`).
2. Load the data (reference data, districts, hospitals, sample cases, users):
   `cd backend && .venv/bin/python -m app.migrate_db --to "<connection string>"`
   (copies every table, verifies row counts, resets id sequences, refuses to overwrite a non-empty database without `--force`).

## 2. Configure
| Variable | Value |
|---|---|
| `EWS_DATABASE_URL` | the Neon connection string |
| `EWS_JWT_SECRET` | random string, 32+ characters (`openssl rand -hex 32`). **Required**: with `EWS_ENV=production` the app refuses to start on the default secret |
| `GEMINI_API_KEY` or `ANTHROPIC_API_KEY` | optional; without one Ask AI answers from the stored analysis |
| `EWS_CORS_ORIGINS` | only if the web app is hosted on a different domain than the API |

## 3. Run
- Local, production-like: `docker compose up --build` → http://localhost:8000
- Any container host (Render, Railway, Fly.io, Cloud Run): build the root `Dockerfile`, set the variables above, expose port `$PORT`. Health check: `GET /api/health`.
- Without Docker: `cd frontend && npm ci && npm run build`, then `cd backend && EWS_ENV=production uvicorn app.main:app --host 0.0.0.0 --port 8000` (the API serves `frontend/dist` automatically).

Run **one** API process: it owns the background scheduler (weather every 3 h, analysis every 6 h). Change the demo passwords (`demo1234`) before real use.

## 4. Verify the deployment
`cd backend && .venv/bin/python scripts/e2e_flow.py https://your-host` walks the whole flow against the live service (sign in → upload → analysis → dashboards → approvals → AI chat memory → community → field sync). It exits non-zero on any error. Note it adds a test week of cases and a test report to that database.

## Test layers (before every release)
`backend/scripts/test.sh unit` (146 tests, ~8 s) · `integration` · `system` · `frontend` (types, lint, unit tests) · `live <url>` · `all`; browser checks: `cd frontend && npm run e2e` (needs the demo scenario running).
