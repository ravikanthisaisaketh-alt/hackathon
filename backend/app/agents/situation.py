"""AI Situation Briefing support (9.4 #9): question understanding, supporting evidence, and a computed confidence indicator.

Everything here reads the PRE-COMPUTED results (latest pipeline run) — no agent is re-run per question.

Design rule: the supporting data (charts/tables), the references and the confidence indicator are computed
DETERMINISTICALLY from the database, never by the language model. So they stay trustworthy when the LLM is wrong or
absent (offline mode), and the user can check the answer against the exact numbers it came from.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ActionBrief, Alert, Anomaly, AppConfig, DemandForecast, District, SpatialSignal
from ..reference import DISTRICTS, SUPPLY_ITEMS
from ..services import risk_view as rv
from ..services.freshness import compute_freshness
from .common import CATEGORY_LABEL, CATEGORY_OF, DISEASE_NAME, LEVELS, level_for, risk_settings
from .risk import score_formula

DISEASE_WORDS = {
    "dengue": "dengue", "malaria": "malaria", "chikungunya": "chikungunya", "chik": "chikungunya",
    "diarrhea": "diarrheal", "diarrhoea": "diarrheal", "diarrheal": "diarrheal", "diarrhoeal": "diarrheal", "cholera": "diarrheal", "gastro": "diarrheal",
    "heatstroke": "heat_illness", "heat stroke": "heat_illness", "sunstroke": "heat_illness", "heatwave": "heat_illness", "heat wave": "heat_illness", "heat illness": "heat_illness",
}
CATEGORY_WORDS = {"vector borne": "vector_borne", "vectorborne": "vector_borne", "mosquito": "vector_borne", "water borne": "waterborne", "waterborne": "waterborne", "heat related": "heat"}
TOPICS = [  # (topic, regex) — all matches are kept
    ("briefing", r"\b(situation|sitrep|brief me|briefing|overview|summari[sz]e|state of|big picture)\b"),
    ("redistribution", r"\b(redistribut\w*|transfer\w*|divert\w*|reallocat\w*|rebalanc\w*|shift patients|move patients|refer patients|spare capacity)\b"),
    ("hospital", r"\b(hospitals?|beds?|icu|capacity|overload\w*|overflow|shortages?|short of|occupan\w*|run out)\b"),
    ("medicine", r"\b(medicines?|drugs?|stock|ors|kits?|supplies|supply|iv fluids?)\b"),
    ("staff", r"\b(staff\w*|nurses?|doctors?|workforce)\b"),
    ("alerts", r"\b(alerts?|escalat\w*|urgent|emergency)\b"),
    ("actions", r"\b(actions?|recommend\w*|approv\w*|should we|what should|prevent\w*|interventions?|pending)\b"),
    ("data_quality", r"\b(data quality|missing|reporting|backlog|anomal\w*|spikes?|gaps?|artifacts?|unreliable|noise)\b"),
    ("spread", r"\b(spread\w*|neighbou?r\w*|clusters?|hotspots?|next district)\b"),
    ("weather", r"\b(weather|rain\w*|temperature|flood\w*|monsoon|humid\w*|environment\w*)\b"),
    ("accuracy", r"\b(accura\w*|backtest|reliab\w*|trust|predicted vs|how good|precision|recall)\b"),
    ("method", r"\b(how is|how are|how do you|how does|explain the score|methodolog\w*|weighting|calculated)\b"),
    ("risk", r"\b(risk\w*|highest|worst|top|rank\w*|which districts?|most affected|danger\w*)\b"),
]
HORIZON_NEXT = r"\b(next week|next 7|next seven|coming week|coming days|forecast\w*|projected|projection|outlook|will|expect\w*)\b"


def _norm(q: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", q.lower()).strip() + " "


@dataclass
class Intent:
    topics: list[str] = field(default_factory=list)
    disease: str | None = None
    category: str | None = None
    districts: list[str] = field(default_factory=list)
    horizon: str = "now"
    understood: bool = True

    def describe(self) -> str:
        bits = []
        if self.topics:
            bits.append(" + ".join(t.replace("_", " ") for t in self.topics[:3]))
        if self.disease:
            bits.append(DISEASE_NAME[self.disease])
        elif self.category:
            bits.append(CATEGORY_LABEL[self.category])
        if self.districts:
            bits.append(", ".join(self.districts[:3]))
        bits.append("next 7 days" if self.horizon == "7d" else "this week")
        return "Interpreted as: " + " · ".join(bits) if self.understood else "I could not map this to a specific analysis; showing the overall risk picture."


def parse(question: str) -> Intent:
    q = _norm(question)
    it = Intent()
    for w, d in DISEASE_WORDS.items():
        if f" {w} " in q:
            it.disease = d
            break
    if not it.disease:
        for w, c in CATEGORY_WORDS.items():
            if f" {w} " in q:
                it.category = c
                break
    if it.disease:
        it.category = CATEGORY_OF[it.disease]
    aliases = {}
    for d in DISTRICTS:
        for k in (d.name, d.hq, *d.aliases):
            aliases[re.sub(r"[^a-z0-9]+", " ", k.lower()).strip()] = d.name
    it.districts = sorted({real for a, real in aliases.items() if f" {a} " in q})
    for topic, rx in TOPICS:
        if re.search(rx, q):
            it.topics.append(topic)
    # "How is Guntur doing?" asks for a status, not for the scoring method
    if "method" in it.topics and it.districts and not re.search(r"\b(how do you|how does|explain the score|methodolog\w*|weighting|calculated)\b", q):
        it.topics.remove("method")
    # a heat word is a disease/category cue, not a weather question, unless weather words are also present
    if it.disease == "heat_illness" and "weather" in it.topics and not re.search(r"\b(weather|temperature|forecast)\b", q):
        it.topics.remove("weather")
    if it.disease and "risk" not in it.topics and not any(t in it.topics for t in ("hospital", "medicine", "alerts", "actions", "briefing")):
        it.topics.insert(0, "risk")
    if it.districts and not any(t in it.topics for t in ("hospital", "medicine", "alerts", "actions", "data_quality", "spread", "weather", "accuracy", "method", "briefing")):
        it.topics.insert(0, "district")
    if re.search(HORIZON_NEXT, q):
        it.horizon = "7d"
    if not it.topics:
        it.topics, it.understood = ["risk"], False
    return it


# --------------------------------------------------------------------------------------------------
# evidence builders: each returns {id,title,kind,...,source,link,text, involved:{districts,categories}, uses_forecast, sources}
# --------------------------------------------------------------------------------------------------
def _ctx(db: Session):
    run = rv.latest_run(db)
    if not run:
        return None
    names = {d.id: d.name for d in db.scalars(select(District))}
    return {"run": run, "names": names, "table": rv.risk_table(db, run.id), "cfg": risk_settings(db), "as_of": run.as_of_week.isoformat() if run.as_of_week else None}


def _src(c, what="Risk scores") -> str:
    return f"{what} · analysis run #{c['run'].id} · data through week of {c['as_of']}"


def disease_ranking(db: Session, c: dict, disease: str | None, category: str | None, horizon: str, top: int = 8) -> dict:
    cat = category or CATEGORY_OF[disease]
    rows = []
    for did, cats in c["table"].items():
        r = cats.get(cat)
        if not r:
            continue
        if disease and horizon == "now":
            d = r["diseases"].get(disease, {})
            score = score_formula(d.get("E", 0.0), r["weather"], c["cfg"])
            rows.append({"did": did, "score": round(score, 1), "level": level_for(score, c["cfg"]), "growth": d.get("growth"), "recent": d.get("recent"), "ratio": d.get("level_ratio"), "anomaly": d.get("anomaly"), "weather": r["weather"], "conf": r["data_confidence"]})
        else:
            sc, lv = (r["score_7d"], r["level_7d"]) if horizon == "7d" else (r["score"], r["level"])
            d = r["diseases"].get(disease, {}) if disease else r["diseases"].get(r["lead_disease"], {})
            rows.append({"did": did, "score": sc, "level": lv, "growth": d.get("growth"), "recent": d.get("recent"), "ratio": d.get("level_ratio"), "anomaly": d.get("anomaly"), "weather": r["weather"], "conf": r["data_confidence"]})
    # same ordering rule as the platform: level, then score (density is only a tie-break there; not needed for display)
    rows.sort(key=lambda x: (-LEVELS.index(x["level"]), -x["score"]))
    rows = rows[:top]
    label = DISEASE_NAME[disease] if disease else CATEGORY_LABEL[cat]
    when = "next 7 days" if horizon == "7d" else "this week"
    note = ""
    if disease and horizon == "7d":
        note = f" (the 7-day outlook is computed for the whole {CATEGORY_LABEL[cat].lower()} category, not {DISEASE_NAME[disease]} alone)"
    lines = [f"**{label} — highest risk {when}**{note}:"]
    for i, r in enumerate(rows[:5], 1):
        g = f"cases {'up' if (r['growth'] or 0) >= 0 else 'down'} {abs((r['growth'] or 0) * 100):.0f}% over the last fortnight ({r['recent']:.0f}/wk now)" if r["recent"] is not None else "no case data"
        flag = {"backlog_artifact": " [latest jump looks like a reporting backlog]", "reporting_gap": " [latest week not reported]", "unconfirmed_spike": " [first-week spike, unconfirmed]"}.get(r["anomaly"] or "", "")
        lines.append(f"{i}. {c['names'][r['did']]} — {r['level']} (score {r['score']}): {g}{flag}")
    return {"id": "disease_ranking", "title": f"{label} risk score by district ({when})", "kind": "bar", "unit": "risk score (0–100)",
            "data": [{"label": c["names"][r["did"]], "value": r["score"], "level": r["level"], "note": (f"cases {r['growth'] * 100:+.0f}%" if r["growth"] is not None else "")} for r in rows],
            "source": _src(c), "link": "/", "text": "\n".join(lines), "involved": {"districts": [r["did"] for r in rows], "categories": [cat]},
            "uses_forecast": horizon == "7d", "sources": ["cases", "weather"], "conf_values": [r["conf"] for r in rows]}


def risk_ranking(db: Session, c: dict, horizon: str, top: int = 8) -> dict:
    ranking = rv.ranked(db, c["table"])
    key = ("level_7d", "score_7d") if horizon == "7d" else ("level", "score")
    rows = sorted(ranking, key=lambda r: (-LEVELS.index(r[key[0]]), -r[key[1]]))[:top]
    when = "next 7 days" if horizon == "7d" else "this week"
    lines = [f"**Highest-risk districts {when}** (all disease categories; weather counts only as a gated factor):"]
    for i, r in enumerate(rows[:5], 1):
        cat = CATEGORY_LABEL[r["category_7d" if horizon == "7d" else "category"]]
        top_f = next((f["label"] for f in c["table"][r["district_id"]][r["category_7d" if horizon == "7d" else "category"]]["factors"] if f["group"] == "case_evidence"), "")
        lines.append(f"{i}. {r['district']} — {r[key[0]]} (score {r[key[1]]}), {cat}: {top_f}")
    return {"id": "risk_ranking", "title": f"Overall risk score by district ({when})", "kind": "bar", "unit": "risk score (0–100)",
            "data": [{"label": r["district"], "value": r[key[1]], "level": r[key[0]], "note": ""} for r in rows], "source": _src(c), "link": "/", "text": "\n".join(lines),
            "involved": {"districts": [r["district_id"] for r in rows], "categories": [r["category_7d" if horizon == "7d" else "category"] for r in rows]}, "uses_forecast": horizon == "7d", "sources": ["cases", "weather"],
            "conf_values": [c["table"][r["district_id"]][r["category_7d" if horizon == "7d" else "category"]]["data_confidence"] for r in rows]}


def _demand_rows(db: Session, c: dict):
    return db.scalars(select(DemandForecast).where(DemandForecast.run_id == c["run"].id)).all()


def hospital_pressure(db: Session, c: dict, top: int = 8) -> dict:
    rows = sorted(_demand_rows(db, c), key=lambda r: -(r.detail["beds"]["projected_occupancy_pct"] or 0))[:top]
    fac = []
    for r in _demand_rows(db, c):
        for f in r.detail.get("facilities", []):
            if f["status"] == "overloaded":
                fac.append({"district": c["names"][r.district_id], **f})
    fac.sort(key=lambda f: -f["projected_pct"])
    A = ((c["run"].summary or {}).get("resource") or {}).get("assumptions") or {}
    lines = [f"**Hospital bed pressure next week** (planning scenario, method '{(c['run'].summary or {}).get('resource', {}).get('method', 'cases')}' — assumptions adjustable):"]
    for r in rows[:5]:
        b = r.detail["beds"]
        lines.append(f"- {c['names'][r.district_id]}: projected {b['projected_occupancy_pct']}% occupancy ({b['surge_needed']:g} surge beds vs {b['free']} free)" + (f" — **~{b['gap']:g} beds short**" if b["gap"] > 0 else ""))
    if fac:
        lines.append("Facilities projected overloaded: " + "; ".join(f"{f['name']} ({f['district']}, {f['projected_pct']}%)" for f in fac[:5]) + ".")
    else:
        lines.append("No individual facility is projected overloaded.")
    return {"id": "hospital_pressure", "title": "Projected bed occupancy next week (current + assumption-driven surge)", "kind": "stacked", "unit": "% of beds",
            "data": [{"label": c["names"][r.district_id], "value": round(100 * r.detail["beds"]["occupied"] / max(r.detail["beds"]["total"], 1), 1), "value2": round(100 * r.detail["beds"]["surge_needed"] / max(r.detail["beds"]["total"], 1), 1),
                      "level": "Critical" if r.gap_level == "shortfall" else "Watch" if r.gap_level == "watch" else "Normal"} for r in rows],
            "source": _src(c, "Demand forecast"), "link": "/hospitals", "text": "\n".join(lines), "involved": {"districts": [r.district_id for r in rows], "categories": []},
            "uses_forecast": True, "sources": ["hospital_status", "cases"], "conf_values": [], "overloaded_facilities": fac[:10]}


def redistribution_evidence(db: Session, c: dict, top: int = 6) -> dict:
    ts = ((c["run"].summary or {}).get("resource") or {}).get("transfers", [])
    ts = [t for t in ts if t["kind"] != "medicine"][:top] + [t for t in ts if t["kind"] == "medicine"][:2]
    lines = ["**Suggested redistribution** (advisory — needs approval via the action brief):"] if ts else ["No redistribution is needed or possible under the current assumptions."]
    for t in ts[:6]:
        what = f"{t['quantity']} {t['unit']}" + (f" of {t['item_name']}" if t["item_name"] else "")
        lines.append(f"- {t['from']['name']} → {t['to']['name']}{' (adjacent district ' + t['to']['district'] + ')' if t['cross_district'] else ''}: {what}, {t['distance_km']} km")
    return {"id": "redistribution", "title": "Recommended resource redistribution", "kind": "table", "columns": ["Resource", "From", "To", "Quantity", "Distance"],
            "rows": [[("ICU" if t["kind"] == "icu" else "Beds" if t["kind"] == "beds" else t["item_name"]), t["from"]["name"], t["to"]["name"] + (f" ({t['to']['district']})" if t["cross_district"] else ""), f"{t['quantity']} {t['unit']}", f"{t['distance_km']} km"] for t in ts],
            "source": _src(c, "Resource forecast"), "link": "/hospitals", "text": "\n".join(lines), "involved": {"districts": list({t["from"]["district_id"] for t in ts}), "categories": []}, "uses_forecast": True, "sources": ["hospital_status"], "conf_values": []}


def medicine_evidence(db: Session, c: dict, top: int = 8) -> dict:
    rows = []
    for r in _demand_rows(db, c):
        for m in r.detail["medicines"]:
            if m["status"] == "shortfall" and m["surge_units_7d"] > 0:
                rows.append((m["shortfall_units"], c["names"][r.district_id], m["name"], m["unit"], m["projected_days_cover"], r.district_id))
    rows.sort(reverse=True)
    lines = ["**Projected medicine shortfalls (next 7 days):**"] + [f"- {d}: {n} short by ~{u:,} {unit}" for u, d, n, unit, _cv, _i in rows[:6]] if rows else ["No district is projected to run short of tracked medicines."]
    return {"id": "medicine", "title": "Projected medicine shortfall (units, next 7 days)", "kind": "table", "columns": ["District", "Item", "Short by", "Days of cover"],
            "rows": [[d, n, f"~{u:,} {unit}", cv if cv is not None else "∞"] for u, d, n, unit, cv, _i in rows[:top]], "source": _src(c, "Demand forecast"), "link": "/hospitals", "text": "\n".join(lines),
            "involved": {"districts": list({x[5] for x in rows[:top]}), "categories": []}, "uses_forecast": True, "sources": ["hospital_status", "cases"], "conf_values": []}


def weather_evidence(db: Session, c: dict, category: str | None, top: int = 8) -> dict:
    wa = db.get(AppConfig, "weather_analysis")
    names = c["names"]
    rows = []
    for did, w in (wa.value["districts"] if wa else {}).items():
        for cat, m in w.get("models", {}).items():
            if category and cat != category:
                continue
            if m["triggered"]:
                lab = {p["id"]: p["label"] for p in m["patterns"]}
                rows.append((m["index"], names[int(did)], CATEGORY_LABEL[cat], ", ".join(lab[i] for i in m["triggered"][:3]), int(did), cat))
    rows.sort(reverse=True)
    lines = ["**Weather patterns triggered** (risk factors only — weather alone is not an outbreak):"] + [f"- {n} ({cat}, index {i:.2f}): {p}" for i, n, cat, p, _d, _c in rows[:6]] if rows else ["No disease-specific weather pattern is triggered right now."]
    return {"id": "weather", "title": "Disease-specific weather patterns triggered", "kind": "table", "columns": ["District", "Disease type", "Index", "Patterns fired"],
            "rows": [[n, cat, f"{i:.2f}", p] for i, n, cat, p, _d, _c in rows[:top]], "source": _src(c, "Weather analysis"), "link": "/", "text": "\n".join(lines),
            "involved": {"districts": [r[4] for r in rows[:top]], "categories": list({r[5] for r in rows[:top]})}, "uses_forecast": True, "sources": ["weather"], "conf_values": []}


def alerts_evidence(db: Session, c: dict) -> dict:
    al = db.scalars(select(Alert).where(Alert.status.in_(["open", "acknowledged", "assigned", "under_review"]))).all()
    al.sort(key=lambda a: -LEVELS.index(a.level))
    lines = ["**Active alerts:**"] + [f"- [{a.level}] {a.headline} — {a.status.replace('_', ' ')}{' (ESCALATED)' if a.escalated else ''}; cross-check {a.crosscheck.get('agrees', '?')}/3 agree" for a in al[:8]] if al else ["There are no active alerts."]
    return {"id": "alerts", "title": "Active alerts and cross-check result", "kind": "table", "columns": ["Level", "District", "Status", "Cross-check"],
            "rows": [[a.level, c["names"][a.district_id], a.status.replace("_", " ") + (" · escalated" if a.escalated else ""), f"{a.crosscheck.get('agrees', '?')}/3 agree"] for a in al[:10]],
            "source": _src(c, "Alerts"), "link": "/briefs", "text": "\n".join(lines), "involved": {"districts": [a.district_id for a in al[:10]], "categories": [a.category for a in al[:10]]}, "uses_forecast": False, "sources": ["cases"],
            "conf_values": [], "held": sum(1 for a in al if a.status == "under_review")}


def data_quality_evidence(db: Session, c: dict) -> dict:
    last = db.scalar(select(Anomaly.week_start).where(Anomaly.run_id == c["run"].id).order_by(Anomaly.week_start.desc()).limit(1))
    order = {"backlog_artifact": 0, "under_reported": 1, "reporting_gap": 2, "unconfirmed_spike": 3, "real_spike": 4}
    rows = sorted(db.scalars(select(Anomaly).where(Anomaly.run_id == c["run"].id, Anomaly.week_start == last, Anomaly.kind.in_(list(order)))), key=lambda a: (order[a.kind], a.district_id))
    seen, out = set(), []
    for a in rows:
        if a.kind == "reporting_gap":
            if a.district_id in seen:
                continue
            seen.add(a.district_id)
        out.append(a)
    lines = ["**Data-quality findings, latest week:**"] + [f"- [{a.kind.replace('_', ' ')}] {a.explanation}" for a in out[:6]] if out else ["No data-quality problems were flagged."]
    return {"id": "data_quality", "title": "Flagged weeks: reporting problems vs real spikes", "kind": "table", "columns": ["District", "Disease", "Finding", "Confidence"],
            "rows": [[c["names"][a.district_id], DISEASE_NAME[a.disease_code], a.kind.replace("_", " "), f"{round(a.confidence * 100)}%"] for a in out[:10]], "source": _src(c, "Anomaly detection"), "link": "/",
            "text": "\n".join(lines), "involved": {"districts": list({a.district_id for a in out[:10]}), "categories": []}, "uses_forecast": False, "sources": ["cases"], "conf_values": []}


def district_evidence(db: Session, c: dict, names: list[str]) -> dict:
    ids = {v: k for k, v in c["names"].items()}
    lines, data, involved, confs, link = [], [], [], [], "/"
    for n in names[:2]:
        did = ids[n]
        cats = c["table"].get(did, {})
        link = f"/districts/{did}"
        lines.append(f"**{n}**:")
        for cat, r in cats.items():
            if r["data_status"] == "insufficient":
                lines.append(f"- {CATEGORY_LABEL[cat]}: insufficient data to judge risk ({r['data_note']}). This is not the same as low risk.")
                data.append({"label": f"{n} · {CATEGORY_LABEL[cat]}", "value": r["score"], "level": r["level"], "status": "insufficient", "note": r["data_note"] or ""})
                continue
            lines.append(f"- {CATEGORY_LABEL[cat]}: {r['level']} (score {r['score']}), next 7 days {r['level_7d']} ({r['score_7d']}). " + " ".join(f["label"] for f in r["factors"][:2])
                         + (f" Limited data: {r['data_note']}." if r["data_status"] == "limited" else ""))
            data.append({"label": f"{n} · {CATEGORY_LABEL[cat]}", "value": r["score"], "level": r["level"], "status": r["data_status"], "note": f"7-day {r['score_7d']}"})
            confs.append(r["data_confidence"])
        involved.append(did)
    return {"id": "district", "title": "Risk score by category", "kind": "bar", "unit": "risk score (0–100)", "data": data, "source": _src(c), "link": link, "text": "\n".join(lines),
            "involved": {"districts": involved, "categories": list(CATEGORY_LABEL)}, "uses_forecast": True, "sources": ["cases", "weather"], "conf_values": confs}


def spread_evidence(db: Session, c: dict) -> dict:
    sig = db.scalars(select(SpatialSignal).where(SpatialSignal.run_id == c["run"].id, SpatialSignal.kind == "spread").order_by(SpatialSignal.strength.desc()).limit(8)).all()
    lines = ["**Predicted spread to adjacent districts (1–2 weeks):**"] + [f"- {s.detail['from']} → {s.detail['to']} ({s.detail['disease']}, pressure {s.strength}, {s.detail['km']} km)" for s in sig[:6]] if sig else ["No spread to neighbouring districts is predicted."]
    return {"id": "spread", "title": "Predicted spread pressure between adjacent districts", "kind": "table", "columns": ["From", "To", "Disease", "Pressure", "Distance"],
            "rows": [[s.detail["from"], s.detail["to"], s.detail["disease"], s.strength, f"{s.detail['km']} km"] for s in sig], "source": _src(c, "Geospatial agent"), "link": "/", "text": "\n".join(lines),
            "involved": {"districts": [s.district_id for s in sig if s.district_id] + [s.target_id for s in sig if s.target_id], "categories": []}, "uses_forecast": True, "sources": ["cases"], "conf_values": []}


def actions_evidence(db: Session, c: dict) -> dict:
    bs = db.scalars(select(ActionBrief).where(ActionBrief.status.in_(["proposed", "approved", "modified"])).order_by(ActionBrief.priority, ActionBrief.id.desc()).limit(8)).all()
    lines = ["**Action briefs awaiting decision or in progress:**"] + [f"- P{b.priority} {b.title} [{b.status}]: {b.items[0]['text']}" for b in bs[:5]] if bs else ["No action briefs are pending."]
    return {"id": "actions", "title": "Action briefs (priority, status)", "kind": "table", "columns": ["Priority", "District", "Category", "Status"],
            "rows": [[f"P{b.priority}", c["names"][b.district_id], CATEGORY_LABEL[b.category], b.status] for b in bs], "source": _src(c, "Action briefs"), "link": "/briefs", "text": "\n".join(lines),
            "involved": {"districts": [b.district_id for b in bs], "categories": [b.category for b in bs]}, "uses_forecast": False, "sources": ["cases"], "conf_values": []}


def accuracy_evidence(db: Session, c: dict) -> dict | None:
    bt = db.get(AppConfig, "backtest")
    if not bt:
        return None
    v = bt.value
    rows = [[CATEGORY_LABEL[k], f"{x['improvement_pct']}%" if x["improvement_pct"] is not None else "n/a", x["alert_watch_plus"]["precision"], x["alert_watch_plus"]["recall"]] for k, x in v["categories"].items()]
    return {"id": "accuracy", "title": "Backtest: forecast error vs 'same as last week' and Watch+ alert accuracy", "kind": "table", "columns": ["Category", "Forecast error reduction", "Alert precision", "Alert recall"], "rows": rows,
            "source": f"Backtest · trained to {v['train_cutoff']}, {v['n_evaluations']} district-weeks (simulated data)", "link": "/reports",
            "text": "**Walk-forward backtest (simulated data):**\n" + "\n".join(f"- {r[0]}: forecast error {r[1]} lower than 'same as last week'; Watch+ alerts precision {r[2]}, recall {r[3]}" for r in rows),
            "involved": {"districts": [], "categories": []}, "uses_forecast": False, "sources": [], "conf_values": []}


BUILDERS = {"risk": lambda db, c, it: (disease_ranking(db, c, it.disease, it.category, it.horizon) if (it.disease or it.category) else risk_ranking(db, c, it.horizon)),
            "district": lambda db, c, it: district_evidence(db, c, it.districts), "hospital": lambda db, c, it: hospital_pressure(db, c), "redistribution": lambda db, c, it: redistribution_evidence(db, c),
            "medicine": lambda db, c, it: medicine_evidence(db, c), "staff": lambda db, c, it: hospital_pressure(db, c), "weather": lambda db, c, it: weather_evidence(db, c, it.category),
            "alerts": lambda db, c, it: alerts_evidence(db, c), "data_quality": lambda db, c, it: data_quality_evidence(db, c), "spread": lambda db, c, it: spread_evidence(db, c),
            "actions": lambda db, c, it: actions_evidence(db, c), "accuracy": lambda db, c, it: accuracy_evidence(db, c)}
PRIORITY = ["redistribution", "hospital", "medicine", "staff", "district", "risk", "weather", "alerts", "actions", "data_quality", "spread", "accuracy"]


def build_evidence(db: Session, it: Intent, limit: int = 2) -> list[dict]:
    c = _ctx(db)
    if not c:
        return []
    out, seen = [], set()
    for t in sorted([t for t in it.topics if t in BUILDERS], key=PRIORITY.index):
        ev = BUILDERS[t](db, c, it)
        if ev and ev["id"] not in seen:
            seen.add(ev["id"])
            out.append(ev)
        if len(out) >= limit:
            break
    if not out:
        out.append(risk_ranking(db, c, it.horizon))
    return out


# --------------------------------------------------------------------------------------------------
# confidence indicator
# --------------------------------------------------------------------------------------------------
FRESH_SCORE = {"fresh": 1.0, "aging": 0.7, "stale": 0.4, "missing": 0.2}
FRESH_NAME = {"cases": "weekly case data", "weather": "weather data", "hospital_status": "hospital capacity data"}


def confidence(db: Session, it: Intent, evidence: list[dict]) -> dict:
    c = _ctx(db)
    if not c or not evidence:
        return {"level": "Low", "score": 0.1, "reasons": [{"effect": "-", "text": "No analysis has been run yet."}]}
    reasons, comps = [], []     # comps: (weight, value)

    # 1. data freshness of the sources this answer rests on
    fr = {f["key"]: f for f in compute_freshness(db)}
    srcs = sorted({s for e in evidence for s in e.get("sources", [])})
    if srcs:
        vals = [(s, FRESH_SCORE[fr[s]["status"]]) for s in srcs if s in fr]
        worst = min(vals, key=lambda x: x[1])
        comps.append((0.25, worst[1]))
        stale = [FRESH_NAME[s] for s, v in vals if v < 1.0 and s in FRESH_NAME]
        reasons.append({"effect": "-" if stale else "+", "text": ("Data freshness: " + ", ".join(f"{FRESH_NAME[s]} is {fr[s]['status']}" for s, v in vals if v < 1.0)) if stale else "All data sources this answer uses are fresh."})

    # 2. completeness of the latest report in the districts involved
    inv = sorted({d for e in evidence for d in e["involved"]["districts"]})
    if inv:
        missing = [c["names"][d] for d in inv if any(x.get("anomaly") == "reporting_gap" for cat in c["table"].get(d, {}).values() for x in cat["diseases"].values())]
        share = len(missing) / len(inv)
        comps.append((0.2, 1.0 - min(1.0, share * 1.5)))
        reasons.append({"effect": "-" if missing else "+", "text": f"Latest weekly report missing for {', '.join(missing[:4])}{'…' if len(missing) > 4 else ''} — their figures rest on earlier weeks." if missing else "Latest weekly reports are in for every district involved."})

    # 3. the risk engine's own data-confidence for the rows used
    cv = [v for e in evidence for v in e.get("conf_values", [])]
    if cv:
        m = sum(cv) / len(cv)
        comps.append((0.25, m))
        reasons.append({"effect": "+" if m >= 0.75 else "-", "text": f"Risk-engine data confidence averages {m * 100:.0f}% for these districts" + (" (small counts and missing weeks lower it)." if m < 0.75 else ".")})

    # 4. forecast uncertainty, when the answer is a projection
    if any(e.get("uses_forecast") for e in evidence):
        widths = []
        for did in inv:
            for cat in c["table"].get(did, {}).values():
                p = cat.get("projection")
                if p and p["cases_next"] > 5:
                    widths.append((p["cases_hi"] - p["cases_lo"]) / p["cases_next"])
        if widths:
            w = sum(widths) / len(widths)
            comps.append((0.15, max(0.2, 1.0 - min(0.8, w / 1.6))))
            reasons.append({"effect": "-" if w > 0.6 else "+", "text": f"Projections carry an 80% interval about ±{w * 50:.0f}% of the central estimate" + (" — treat the numbers as a range." if w > 0.6 else ".")})
        else:
            comps.append((0.15, 0.7))
            reasons.append({"effect": "info", "text": "This answer includes planning projections that depend on adjustable assumptions."})

    # 5. alerts held by the cross-check agents
    held = sum(e.get("held", 0) for e in evidence)
    if held:
        reasons.append({"effect": "-", "text": f"{held} alert(s) are held for review: the verifier agents did not agree strongly enough to issue them."})
        comps.append((0.1, 0.6))

    # 6. was the question understood?
    comps.append((0.15, 1.0 if it.understood else 0.3))
    if not it.understood:
        reasons.append({"effect": "-", "text": "The question did not map to a specific analysis, so the overall picture is shown instead."})
    reasons.append({"effect": "info", "text": "Case, hospital and facility data are simulated in this MVP."})

    w = sum(x[0] for x in comps)
    score = sum(x[0] * x[1] for x in comps) / w if w else 0.0
    if not it.understood:
        score = min(score, 0.45)       # a question we could not interpret must never look confident, however fresh the data
    level = "High" if score >= 0.75 else "Medium" if score >= 0.5 else "Low"
    return {"level": level, "score": round(score, 2), "reasons": reasons}


def references(evidence: list[dict]) -> list[dict]:
    seen, out = set(), []
    for e in evidence:
        key = (e["source"], e["link"])
        if key not in seen:
            seen.add(key)
            out.append({"label": e["source"], "link": e["link"], "evidence": e["title"]})
    return out


def public(e: dict) -> dict:
    """Evidence as sent to the browser (drop internals)."""
    return {k: v for k, v in e.items() if k not in ("involved", "conf_values", "sources", "uses_forecast", "text", "overloaded_facilities", "held")}
