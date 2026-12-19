import csv
import html
import io

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents import reporting
from ..db import get_db
from ..deps import current_user, require_roles
from ..models import Report
from ..services import risk_view as rv

router = APIRouter(prefix="/api/reports", tags=["reports"], dependencies=[Depends(current_user)])


def _safe(v):
    """CSV/Excel formula-injection guard: never let a cell start with = + - @."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


@router.get("")
def list_reports(db: Session = Depends(get_db)):
    return [{"id": r.id, "kind": r.kind, "title": r.title, "period": r.period_label, "created_at": r.created_at.isoformat() + "Z",
             "headline": r.content.get("headline")} for r in db.scalars(select(Report).order_by(Report.id.desc()).limit(60))]


@router.get("/accuracy")
def accuracy(db: Session = Depends(get_db)):
    return reporting.get_backtest(db) or {}


@router.post("/accuracy/refresh", dependencies=[Depends(require_roles("dmho", "admin"))])
def refresh_accuracy(db: Session = Depends(get_db)):
    v = reporting.get_backtest(db, refresh=True)
    db.commit()
    return v


class GenIn(BaseModel):
    kind: str = "daily"


@router.post("/generate", dependencies=[Depends(require_roles("dmho", "admin"))])
def generate(body: GenIn, db: Session = Depends(get_db)):
    run = rv.latest_run(db)
    if not run:
        raise HTTPException(409, "No pipeline run available yet")
    if body.kind not in ("daily", "weekly"):
        raise HTTPException(422, "kind must be daily or weekly")
    rep = reporting.generate_daily(db, run.id) if body.kind == "daily" else reporting.generate_weekly(db, run.id)
    db.commit()
    return {"id": rep.id, "title": rep.title}


@router.get("/{report_id}")
def get_report(report_id: int, db: Session = Depends(get_db)):
    r = db.get(Report, report_id)
    if not r:
        raise HTTPException(404, "Report not found")
    return {"id": r.id, "kind": r.kind, "title": r.title, "period": r.period_label, "created_at": r.created_at.isoformat() + "Z", "content": r.content}


def _markdown(r: Report) -> str:
    c = r.content
    L = [f"# {r.title}", "", f"*As of surveillance week {c['as_of_week']} · generated {c['generated_at']}*", ""]
    if c.get("scenario"):
        L += [f"> **DEMO SCENARIO:** {c['scenario'].get('name')} — data is simulated.", ""]
    L += ["**Case, hospital and facility data are simulated; weather is live (Open-Meteo).**", "", f"## Headline", c["headline"], "", "## Highest-risk districts", ""]
    for t in c["top_districts"]:
        L.append(f"- **{t['district']}** — {t['level']} ({t['score']}), 7-day {t['level_7d']} ({t['score_7d']}) · {t['category']}")
        L += [f"  - {w}" for w in t["why"]]
    a = c["alerts"]
    L += ["", "## Alerts", f"{a['open']} active ({a['under_review']} held for review, {a['escalated']} escalated); {a['opened_in_period']} opened and {a['resolved_in_period']} resolved in the period.", ""]
    L += [f"- [{x['level']}] {x['headline']} — {x['status']}{' (ESCALATED)' if x['escalated'] else ''}" for x in a["list"]]
    b = c["briefs"]
    L += ["", "## Action briefs", f"By status: {b['by_status']}. Decisions in period: {b['decisions_in_period']}.", ""] + [f"- P{x['priority']} awaiting approval: {x['district']} — {x['title']}" for x in b["pending_approval"]]
    dq = c["data_quality"]
    L += ["", "## Data quality", f"Mean 8-week completeness: {dq['mean_completeness_8w']}. Missing latest report: {', '.join(dq['missing_latest_report']) or 'none'}.", ""] + [f"- {n}" for n in dq["notable"]]
    L += ["", "## Hospital demand vs capacity (next week)", ""] + [f"- {d['district']}: {d['gap']} (projected occupancy {d['projected_occupancy_pct']}%, ~{d['beds_gap']} beds short" + (f", short of {', '.join(d['short_items'])}" if d['short_items'] else "") + ")" for d in c["demand"]["districts_with_gap"]]
    if c.get("accuracy"):
        ac = c["accuracy"]
        L += ["", "## Predicted vs actual & alert accuracy", ac["method"], ""]
        for k, v in ac["categories"].items():
            L.append(f"- {k}: forecast MAE {v['mae_model']} vs {v['mae_persistence']} for 'same as last week' ({v['improvement_pct']}% better); Watch+ alerts precision {v['alert_watch_plus']['precision']}, recall {v['alert_watch_plus']['recall']}")
    L += ["", "## How this was produced", ""] + [f"- **{s['agent']}**: {s['summary']}" for s in c["pipeline_trace"]]
    return "\n".join(L)


@router.get("/{report_id}/download")
def download(report_id: int, format: str = Query("md", pattern="^(md|csv|html)$"), db: Session = Depends(get_db)):
    r = db.get(Report, report_id)
    if not r:
        raise HTTPException(404, "Report not found")
    fname = f"{r.kind}_report_{r.period_label.replace(' ', '_')}"
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["district", "level_now", "score_now", "main_category", "level_7d", "score_7d", "weather_advisory_only"])
        for x in r.content["ranking"]:
            w.writerow([_safe(x["district"]), x["level"], x["score"], _safe(x["category"]), x["level_7d"], x["score_7d"], x["advisory"]])
        return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{fname}.csv"'})
    md = _markdown(r)
    if format == "md":
        return Response(md, media_type="text/markdown", headers={"Content-Disposition": f'attachment; filename="{fname}.md"'})
    body = "".join(f"<p>{html.escape(line)}</p>" if not line.startswith("#") else f"<h2>{html.escape(line.lstrip('# '))}</h2>" for line in md.splitlines() if line.strip())
    page = f"<!doctype html><meta charset='utf-8'><title>{html.escape(r.title)}</title><style>body{{font:14px/1.5 system-ui;max-width:820px;margin:2rem auto;padding:0 1rem}}h2{{margin-top:1.6rem}}p{{margin:.3rem 0}}</style>{body}"
    return Response(page, media_type="text/html", headers={"Content-Disposition": f'attachment; filename="{fname}.html"'})
