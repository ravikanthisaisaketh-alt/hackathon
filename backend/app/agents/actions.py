"""Preventive Action Agent (9.3 task 7): turns risk + weather + location + demand gaps into a prioritised plan.

Deterministic playbooks (reviewable, auditable) rather than free-form generation: every recommendation carries
the `why` that triggered it. Output is a DRAFT brief; nothing is executed without officer approval (enforced in
the briefs API, not here).
"""
from __future__ import annotations

import time

from .common import CATEGORY_LABEL, DISEASE_NAME, trace_step
from .integration import CleanData

TRIBAL = {"ASR", "PVM", "PLV"}
PRIORITY_OF_LEVEL = {"Critical": 1, "High Alert": 2, "Watch": 3, "Normal": 3}


def _a(i: int, text: str, owner: str, due: int, why: str, source: str = "playbook") -> dict:
    return {"id": f"a{i}", "text": text, "owner": owner, "due_days": due, "why": why, "source": source}


def _vector(lead, rank, ctx):
    items = [
        ("Intensify weekly larval source reduction (stagnant water in coolers, tyres, overhead tanks, construction sites) in reporting wards/villages.", "District Vector-Borne Disease Control Officer", 3, "Cases are rising; larval control is the main lever for vector-borne disease."),
        ("Run house-to-house fever surveys through ANMs/ASHAs in wards with reported cases; refer suspected cases for testing.", "DMHO / PHC Medical Officers", 5, "Finds cases early and measures true spread."),
    ]
    if rank >= 2:
        items += [("Pre-position test kits (NS1/IgM or RDT) and confirm platelet/blood-bank availability at the district hospital and CHCs.", "DMHO / DCHS", 2, "Projected demand is rising; testing and supportive care are the bottleneck."),
                  ("Start targeted fogging / indoor residual spraying around confirmed case clusters.", "Municipal / Panchayat Raj with DMHO", 2, "Outbreak response around confirmed cases.")]
    if rank >= 3:
        items.append(("Activate the district rapid-response team; require daily case reporting from private hospitals and labs.", "DMHO", 1, "Critical risk: shorten the reporting loop to daily."))
    if lead == "malaria" and ctx["tribal"]:
        items.append(("Deploy mobile health teams with RDTs and ACT to forest/tribal habitations; distribute long-lasting insecticidal nets.", "Tribal Welfare / DMHO", 3, "Tribal and forested habitations carry the highest malaria burden."))
    if ctx["urban"]:
        items.append(("Coordinate a municipal sanitation drive: solid-waste clearance, drain de-silting, stagnant-water removal.", "Municipal Commissioner", 4, "Dense urban area: breeding sites are widespread."))
    if ctx["wx_rain"]:
        items.append(("Brief field teams: mosquito breeding peaks 2–3 weeks after heavy rain — schedule a repeat source-reduction round after the forecast rain.", "District Vector-Borne Disease Control Officer", 5, f"Forecast rain {ctx['rain_mm']:.0f} mm next 7 days."))
    items.append(("Issue IEC messages (dry-day drive, fever → test early, avoid self-medication with NSAIDs for suspected dengue).", "District Information Officer", 3, "Early care-seeking reduces severe disease."))
    return items


def _water(lead, rank, ctx):
    items = [
        ("Chlorinate and test residual chlorine in piped supplies and public sources in affected habitations.", "RWS&S Executive Engineer with DMHO", 2, "Contaminated water is the main transmission route."),
        ("Stock ORS and zinc corners at all PHCs and sub-centres; ASHA door-step ORS distribution in hotspot villages.", "DMHO", 3, "Cheapest way to prevent deaths from dehydration."),
    ]
    if rank >= 2:
        items.append(("Send a rapid-response team to investigate sources (water sampling, hand-pump/tank inspection) and issue a boil-water advisory in hotspot villages.", "DMHO / District Collector", 1, "Case growth suggests a common source."))
    if rank >= 3:
        items.append(("Open temporary ORT/diarrhoea treatment corners and secure buffer IV-fluid stock at the district hospital.", "DCHS", 1, "Critical risk: protect against surge admissions."))
    if ctx["flood"]:
        items.append(("Post-flood sanitation: disinfect wells and tanks, restore safe water before relocation camps are closed.", "Panchayat Raj / RWS&S", 2, f"Flood index {ctx['flood']:.2f} — contamination risk after heavy rain."))
    return items


def _heat(lead, rank, ctx):
    items = [
        ("Issue a heat-health advisory via media and gram panchayats: avoid outdoor work 11:00–16:00, drink water/ORS, check on elderly and children.", "District Information Officer / DMHO", 1, "Heat streak forecast."),
        ("Set up cooling and ORS points at bus stands, markets and worksites (incl. MGNREGA sites); ensure drinking-water supply.", "Panchayat Raj / Municipal", 2, "Reduces exposure for outdoor workers."),
    ]
    if rank >= 2:
        items.append(("Ensure heat-stroke beds and cooling kits at the district hospital and CHCs; brief doctors/nurses on the heat-stroke protocol.", "DCHS", 2, "Heat-illness cases are rising."))
    if rank >= 3:
        items.append(("Activate the Heat Action Plan: daily heat-illness reporting, extended OPD hours, ambulances pre-positioned.", "DMHO / District Collector", 1, "Critical risk."))
    return items


def generate(clean: CleanData, risk: dict, demand: dict, weather: dict, spatial: list[dict], crosscheck: dict) -> tuple[list[dict], dict]:
    t0 = time.time()
    name = clean.districts["name"].to_dict()
    spread_targets: dict[tuple[int, str], list[str]] = {}
    for s in spatial:
        if s["kind"] == "spread":
            spread_targets.setdefault((s["district_id"], s["category"]), []).append(name[s["target_id"]])
    briefs = []
    for did, cats in risk.items():
        row = clean.districts.loc[did]
        for cat, r in cats.items():
            rank = max(r["level_rank"], ["Normal", "Watch", "High Alert", "Critical"].index(r["level_7d"]))
            level = ["Normal", "Watch", "High Alert", "Critical"][rank]
            if rank == 0 and not r["weather_advisory"]:
                continue
            wx = weather.get(did, {})
            ctx = {"tribal": row["code"] in TRIBAL, "urban": row["density"] > 800,
                   "wx_rain": wx.get("forecast", {}).get("rain_7d_mm", 0) >= 60, "rain_mm": wx.get("forecast", {}).get("rain_7d_mm", 0),
                   "flood": wx.get("indices", {}).get("flood", 0) if wx.get("indices", {}).get("flood", 0) >= 0.5 else 0}
            raw = {"vector_borne": _vector, "waterborne": _water, "heat": _heat}[cat](r["lead_disease"], rank, ctx)
            items = [_a(i + 1, *x) for i, x in enumerate(raw)]
            dm = demand.get(did, {})
            if dm.get("beds", {}).get("gap", 0) > 0:
                items.append(_a(len(items) + 1, f"Arrange surge capacity: ~{dm['beds']['surge_needed']:.0f} extra beds needed vs {dm['beds']['free']} free (projected occupancy {dm['beds']['projected_occupancy_pct']}%); convert wards / defer elective admissions.",
                                "DCHS / hospital superintendents", 2, "Demand forecast shows a bed shortfall.", "demand"))
            for m in dm.get("medicines", []):
                if m["status"] == "shortfall" and m["surge_units_7d"] > 0:
                    items.append(_a(len(items) + 1, f"Requisition {m['name']}: ~{m['shortfall_units']:,} {m['unit']} short over the next 7 days (stock {m['stock']:,}).", "District Medical Store / APMSIDC", 2, "Demand forecast shows a supply shortfall.", "demand"))
            # redistribution recommendations from the resource forecaster (advisory; part of the brief, so they need approval)
            by_src: dict[int, list] = {}
            for t in dm.get("transfers", []):
                if t["kind"] in ("beds", "icu") and t["from"]["district_id"] == did:
                    by_src.setdefault((t["kind"], t["from"]["id"]), []).append(t)
            for (kind, _fid), ts in list(by_src.items())[:3]:
                src = ts[0]["from"]["name"]
                tgt = "; ".join(f"{t['quantity']} to {t['to']['name']} ({t['distance_km']} km{', ' + t['to']['district'] if t['cross_district'] else ''})" for t in ts[:3])
                items.append(_a(len(items) + 1, f"Redistribute {'ICU' if kind == 'icu' else 'bed'} load: {src} is projected at {ts[0]['from_pct']}% — refer stable / lower-acuity patients: {tgt}.",
                                "DCHS / hospital superintendents", 2, "Nearby facilities have spare capacity (resource forecast; adjustable assumptions).", "redistribution"))
            for t in [t for t in dm.get("transfers", []) if t["kind"] == "medicine" and t["to"]["district_id"] == did][:2]:
                items.append(_a(len(items) + 1, f"Move ~{t['quantity']:,} {t['unit']} of {t['item_name']} from {t['from']['name']} to {t['to']['name']} ({t['distance_km']} km); projected cover there is only {t['to_cover_days']} days.",
                                "District Medical Store / DCHS", 2, "Projected stock-out at one facility while a nearby one holds surplus.", "redistribution"))
            if dm.get("staff", {}).get("extra_nurses_needed", 0) >= 5:
                items.append(_a(len(items) + 1, f"Plan ~{dm['staff']['extra_nurses_needed']} additional nurse-shifts and ~{dm['staff']['extra_doctors_needed']} doctor-shifts (vacant posts now: {dm['staff']['vacant_nurses']} nurses, {dm['staff']['vacant_doctors']} doctors).", "DCHS", 3, "Surge beds need staffing.", "demand"))
            if spread_targets.get((did, cat)):
                items.append(_a(len(items) + 1, f"Alert neighbouring districts ({', '.join(sorted(set(spread_targets[(did, cat)])))}) to start preparedness — predicted spread over 1–2 weeks.", "DMHO → neighbouring DMHOs", 2, "The analysis expects cases to spread to neighbouring districts.", "spread"))
            ld = r["lead_disease"]
            d = r["detail"]["diseases"][ld]
            proj = r["detail"]["projection"]
            summary = (f"{CATEGORY_LABEL[cat]} risk in {name[did]} is {level} (score {r['score']:.0f} now, {r['score_7d']:.0f} projected). "
                       f"Driver: {DISEASE_NAME[ld]} — {d['recent']:.0f} cases/wk, {d['growth'] * 100:+.0f}% vs the prior fortnight, {d['level_ratio']:.1f}x baseline. " +
                       (f"Model projects ~{proj['cases_next']:.0f} cases next week ({proj['cases_lo']:.0f}–{proj['cases_hi']:.0f}). " if proj else "") +
                       (f"Weather advisory only (no case evidence yet): {CATEGORY_LABEL[cat].lower()} hazard index {r['weather']:.2f}. " if r["weather_advisory"] else ""))
            title = f"{'Weather advisory' if (r['weather_advisory'] and rank == 0) else CATEGORY_LABEL[cat] + ' outbreak risk'} — {name[did]}"
            briefs.append({"district_id": int(did), "category": cat, "priority": PRIORITY_OF_LEVEL[level] if not (r["weather_advisory"] and rank == 0) else 3,
                           "level": level if rank else "Normal", "title": title, "summary": summary.strip(), "items": items,
                           "rationale": {"factors": r["detail"]["factors"], "score": r["score"], "score_7d": r["score_7d"], "evidence": r["evidence"], "weather": r["weather"],
                                         "weather_advisory": r["weather_advisory"], "crosscheck": crosscheck.get((did, cat)), "data_confidence": r["data_confidence"]}})
    briefs.sort(key=lambda b: (b["priority"], -b["rationale"]["score"]))
    step = trace_step("preventive_actions", t0, f"{len(briefs)} draft action brief(s) ({sum(1 for b in briefs if b['priority'] == 1)} P1, {sum(1 for b in briefs if b['priority'] == 2)} P2, "
                      f"{sum(1 for b in briefs if b['priority'] == 3)} P3) from disease/weather/location playbooks + demand gaps; all require officer approval")
    return briefs, step
