# AP Seasonal Disease & Heatwave Early-Warning — MVP

Predicts district-level health risk about 7 days ahead for Andhra Pradesh by combining **live weather**, **disease case
counts** and **hospital capacity** through a multi-agent pipeline, and turns it into prioritised preventive actions that
**an officer must approve**. Primary user: the District Medical & Health Officer (DMHO).

**Status: Sprints 1–4 built, plus High-tier 9.4 #4, #5, #9** — data integration, risk engine, geospatial/demand/action agents, coordinator,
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
`frontend/src/pages/` (Overview, DistrictPage, Briefs, Hospitals, Ask, Reports, Agents, DataPage).

## Known limits
- SQLite for the MVP; portable types for a later PostgreSQL+PostGIS move (add Alembic, geometry column).
- Forecast models are trained on simulated history; holdout skill vs "same as last week" is modest (≈10–20%).
- Not built (explicitly out of scope): 9.4 #5, #6, #8, #9, #10, #11, #12. LLM is used only for Ask AI, not for drafting briefs (playbooks are deterministic by design).
- JWT in localStorage and an in-memory login throttle are demo-grade. Frontend bundle ≈1 MB (code-splitting is a cheap later win).
# hackathon
