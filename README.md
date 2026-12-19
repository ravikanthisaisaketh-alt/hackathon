# AP Seasonal Disease & Heatwave Early-Warning — MVP

Predicts district-level health risk about 7 days ahead for Andhra Pradesh by combining **live weather**, **disease case
counts** and **hospital capacity** through a multi-agent pipeline, and turns it into prioritised preventive actions that
**an officer must approve**. Primary user: the District Medical & Health Officer (DMHO).

**Status: Sprints 1–4 built, plus High-tier 9.4 #4, #5, #9 and the remaining 9.4 #6, #8, #10, #11, #12** — data integration, risk engine, geospatial/demand/action agents, coordinator,
approval workflow, reports, Ask AI, a monsoon-dengue demo scenario, disease-specific weather models, hospital resource forecasting with
redistribution, and an AI situation briefing.

## Run
```bash
./run-demo.sh    # DEMO: monsoon-dengue scenario, pre-computed (instant), works offline.  UI http://127.0.0.1:5173
./run-dev.sh     # REAL-DATA mode: live Open-Meteo weather + simulated cases; background scheduler on
```
Logins (password `demo1234`): `dmho` (full access), `fieldworker` (Guntur only, read + own-district case upload), `admin`.
API docs: http://127.0.0.1:8000/docs · Tests: `cd backend && .venv/bin/python -m pytest -q` (~160 tests, ~4 min).

## Architecture (as specified)
`Frontend → Auth (dmho/field_worker/admin) → Coordinator ⇄ Database`. The dashboard **only reads cached rows**; the heavy
pipeline runs in the background (APScheduler every 6 h, or on demand by a DMHO/admin) as a LangGraph graph:

```
Health Data Integration → [ Weather | Surveillance+Anomaly | Hospital Readiness ]  (parallel)
                        → [ Risk Prediction | Demand Forecasting ]                  (parallel, XGBoost forecasts)
                        → [ Geospatial Intelligence | Resource Forecasting ]        (parallel; resource forecasting extends demand)
                        → Cross-checking agents → Preventive Actions → Coordinator (writes DB, alerts, briefs, reports)
```
Every run records a per-agent trace (Agent pipeline page).

## Key rules implemented
- **Weighting rule:** `score = 100·(0.70·case_evidence + 0.30·weather·(0.5+0.5·case_evidence))`. Weather alone can never exceed
  15 points (→ Normal, shown as a *weather advisory*); case growth is the main evidence; **population density only breaks exact ties**.
  A projection can't add evidence unless cases are actually growing. Tested in `tests/test_risk_rules.py` and the end-to-end scenario.
- **Anomalies:** real spike vs reporting gap vs backlog artifact vs unconfirmed spike; configurable thresholds; geographic clusters.
- **Human in the loop (server-enforced):** only DMHO/admin can approve/modify/reject; **"executed" is only reachable from approved/modified** (409 otherwise); every step is logged.
- **Cross-check (9.4 #7):** 3 independent verifiers (data-quality with veto, corroboration, challenger) must agree (≥2/3, no veto) before an alert is issued; otherwise it is *held for review*; all reasoning is stored.
- **Alerts:** assignment, acknowledgement, resolution notes, history, escalation (24 h; 6 h for Critical).
- **Reports:** daily/weekly (Markdown, CSV, printable HTML) with a leak-free **walk-forward backtest** (predicted vs actual, alert precision/recall).
- **Ask AI:** Claude (`claude-opus-5-5`, set `ANTHROPIC_API_KEY`; override with `EWS_CLAUDE_MODEL`) answers from a snapshot of pre-computed data; falls back to an offline rule-based reader if there is no key, an error, or a refusal. Only district-level aggregates are sent.

## High-tier features (9.4 #4, #5, #9)
- **Disease-specific environmental models** (`agents/weather_models.py`, inside the Weather agent): separate named patterns per category —
  vector-borne (rain 2–5 wks ago, standing water, forecast rain, humid spell; dengue/malaria/chikungunya weighted differently; dry-spell and
  temperature inhibitors), water-borne (prolonged rain, flooding downpour, forecast downpour, first flush, heat+dry spell), heat (consecutive ≥40 °C days,
  severe peak, apparent temperature, warm nights). The UI shows **which patterns fired**, with rule, value and window. Still a *factor* only: the
  weighting rule is unchanged.
- **Hospital resource forecasting** (`agents/demand.py` + `agents/resources.py`): every admission rate, stay, ICU share, staffing ratio and redistribution
  rule is **adjustable** (Hospital readiness → *Adjust assumptions*; instant what-if, save as defaults). Includes a "risk-flagged population" planning
  scenario ("X% of the flagged population may need hospital care"). Projections are compared with current capacity per district **and per facility**, and
  **redistribution** of beds / ICU / medicines is recommended between nearby facilities (same or *adjacent* district, within a distance limit); the
  recommendations are added to the district's action brief and need approval. Labelled as planning scenarios, not predictions.
- **AI situation briefing** (`agents/situation.py` + Ask AI): understands disease-specific questions ("highest dengue risk this week?"), answers from the
  pre-computed data (no pipeline re-run), and attaches **charts/tables, source references and a computed confidence indicator** (freshness, report
  completeness, model confidence, forecast uncertainty). Those are computed deterministically, never by the LLM. One-click situation briefing.

## Remaining 9.4 features (#6, #8, #10, #11, #12)
All five sit beside the agent pipeline: they read the stored run and live capacity, or add their own tables. None changes a risk score or level.
- **#8 Predictive resource allocation** (`agents/allocation.py`, page *Resource allocation*): a state-wide recommender for a limited budget of medical teams
  and supply units. Priority = risk severity × (base + population exposure + resource gap) × travel factor; density is never used. Four strategies are
  computed side by side (risk-weighted with diminishing returns — provably optimal for that objective, worst-first, equal spread, population-proportional) with
  protection / unmet-need / reach / distance metrics and a budget curve, plus network-wide medicine rebalancing (risk-weighted vs nearest-first). Advisory only.
- **#10 Prediction accuracy & model feedback** (`agents/feedback.py`, page *Model feedback*): stored 7-day predictions are compared with case data loaded
  afterwards (**live**, "pending" until the week is reported) and with a leak-free walk-forward **backtest**. Per district × category: false alerts, missed events,
  signed over/under-estimation, calibration by predicted level, largest errors. A model **version history** records every change to settings/features/logic;
  each pipeline run is tagged with its version. Always labelled self-evaluation against simulated/sample data.
- **#6 Scenario simulator** (`agents/scenarios.py`, page *Scenario simulator*): "what if heavy rain continues N weeks", "heatwave N weeks", "cases ×m in a district";
  best / expected / worst side by side, and up to two preventive strategies (vector control, safe water, heat plan, early care, pre-positioned stock, surge beds)
  compared with each other and with doing nothing, including hospital needs. Effect sizes are **adjustable assumptions, not estimates**; scenarios, not predictions.
- **#11 Community reporting** (`services/community.py`; public page **/report**, staff page *Community reports*): no-login form for stagnant water, mosquito
  breeding and heat concerns with GPS or manual location and an optional photo. No personal data is accepted (phone/e-mail/ID patterns are rejected), photos are
  re-encoded without EXIF and shown only to staff, per-address throttle + honeypot. Duplicates (same hazard family within 75 m or same named area, 14 days) become
  confirmations; evidence points auto-validate; validated reports go to the district queue. **Correlation:** ≥3 validated sites in a district whose category risk is
  already High Alert+ "reinforce" that alert (badge + audit event); in a quieter district they only recommend an inspection. Reports never change a risk score.
- **#12 Offline-first field surveillance** (`services/field.py`, page *Field surveillance*): inspections are saved to IndexedDB first and synced when online
  (idempotent, client ids). The server detects exact replays, double entries, **conflicting counts** (both kept, flagged, supervisor resolves) and stale edits, and
  a coverage view shows which areas are on time / incomplete / overdue / never reported, with reporting delay and time spent on the device.
  **Offline use needs the production build** (`./run-demo.sh` serves it; `npm run dev` cannot register the service worker).

## Plain-language redesign and data-quality pass
The whole interface was redesigned for non-technical officials (new friendly look: calm teal palette, larger type, rounded cards, grouped navigation, global search, mobile menu).
- **Alert levels, not scores:** Normal / Moderate Alert / High Alert / Critical Alert / **Insufficient Data** (grey). Colour is always paired with an icon and a label; numeric scores sit inside "View details".
  A district whose latest report is missing is shown as Insufficient Data (never as Normal, never as zero cases).
- **Each disease group has its own status** (mosquito-borne, water-borne, heat); they are never averaged. The only combined view is "highest alert among the groups", and says so.
- **Every AI answer and forecast shows "Data as of: DD/MM/YYYY, HH:MM"** (IST) from the stored analysis, with each source's own time one click away. If the data cannot support an answer, the AI says
  "There is not enough available data to provide a reliable answer." AI figures that are not in the data are rejected; reported facts, assessments and estimates are labelled separately.
- **Hospital-demand estimates state their assumptions** (population considered, assumed %, reference period, limitations) with the full calculation one click away.
- **Resource moves are geographically validated:** only the same or an adjacent district, within the distance limit, with known locations; otherwise "No suitable transfer is currently available" with the reason.
- Missing ICU/staff/ventilator figures are treated as *unknown*, not zero. Interactive: filters by alert level / disease group / time frame, district and hospital search, clickable status tiles, expandable details.

## Neon (PostgreSQL) and end-to-end check
1. Create a project at neon.tech and copy its connection string.
2. `cd backend && .venv/bin/python -m app.migrate_db --to "<connection string>"` copies every table (verifies row counts, resets id sequences; refuses to overwrite a non-empty database without `--force`).
3. Put `EWS_DATABASE_URL=<connection string>` in `backend/.env` and restart. (`postgres://` / `postgresql://` URLs are accepted as Neon shows them.)
4. Check the whole flow: `cd backend && .venv/bin/python scripts/e2e_flow.py` (upload → analysis → dashboards → approvals → AI chat memory → community → field sync). It was run against PostgreSQL 18 with no errors.
AI: set `GEMINI_API_KEY` (or `ANTHROPIC_API_KEY`) in `backend/.env`. Each user's Ask-AI conversation is stored in the database (`chat_messages`) and given to the model as context; "Clear conversation" deletes it.

## Data honesty
| Data | Source |
|---|---|
| Weather (3-yr history, 7-day forecast) | **Live** — Open-Meteo; forecast uncertainty from measured forecast-vs-observed error, floored and widened with lead time |
| Weekly cases, facilities, beds, supplies | **Simulated** (`source='simulated'`), not calibrated to real surveillance |
| Demo scenario (`backend/data/demo.db`) | **Simulated storyline**; flagged by a banner on every page; the real DB is never modified |
| District boundaries | Vardhan-Systems/vardhan-maps (MIT), 28 districts incl. Polavaram & Markapuram |
| Populations | **Approximate** (2011 Census apportioned) — replace before operational use |
| Accuracy numbers | From simulated data: they show the method works end to end, **not** real-world performance |

## Layout
`backend/app/agents/` (one module per agent + `coordinator.py`), `services/` (ingestion, readiness, views), `routers/`, `demo_scenario.py`;
`frontend/src/pages/` (Overview, DistrictPage, Briefs, Hospitals, Allocation, Scenarios, Accuracy, Community, Field, ReportHazard (public), Ask, Reports, Agents, DataPage).

## Known limits
- SQLite for the MVP; portable types for a later PostgreSQL+PostGIS move (add Alembic, geometry column).
- Forecast models are trained on simulated history; holdout skill vs "same as last week" is modest (≈10–20%).
- LLM is used only for Ask AI, not for drafting briefs (playbooks are deterministic by design).
- Field-surveillance area names, community-report and field-survey history in the demo are **simulated** (refs `SIM-…`, source `simulated`). Citizen photos/uploads
  live in `backend/data/uploads/` (git-ignored). The public form has no CAPTCHA; its throttle is per client address and in-memory.
- JWT in localStorage and an in-memory login throttle are demo-grade. Frontend bundle ≈1 MB (code-splitting is a cheap later win).
# hackathon
