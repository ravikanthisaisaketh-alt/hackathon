"""Disease Risk Prediction Agent (9.3 task 2, 9.4 #1) — explainable, separate model path per category.

SCORE (0-100) = 100 * ( W_EVID * E  +  W_WX * W * (GATE + (1-GATE) * E) )

  E  case-evidence 0..1 from CONFIRMED counts: growth rate (50%), level vs seasonal/local baseline (30%),
     consecutive weekly rises (20%), damped hard when weekly counts are small (<25) or the latest report is missing.
  W  weather factor 0..1 (mosquito / flood / heat index from the weather agent).

THE WEIGHTING RULE (spec): weather is a risk FACTOR, not proof of an outbreak. So W only counts at GATE (50%)
strength unless case evidence corroborates it, and E carries 70% of the weight.  Worst case for a district
with terrible weather and ZERO case evidence: 100*0.30*1.0*0.5 = 15 points -> "Normal" (it gets a visible
"weather advisory" instead).  A district with genuinely rising cases therefore always ranks above one with only
risky weather, whatever its population.  Population DENSITY is used only to break exact ties (rank_key).

7-DAY FORWARD ESTIMATE: the XGBoost forecast of next week's cases is turned into projected evidence the same
way; it may add at most PROJECTION_CAP to today's evidence, scaled by observed case growth (flat cases => no uplift), so
a forecast driven by weather features can't leapfrog observed cases.
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from .common import (
    CATEGORIES, CATEGORY_LABEL, DISEASE_NAME, DISEASES_BY_CAT, RiskSettings, DetectionSettings, clip01, level_for, trace_step,
)
from .forecast import GROUP_LABEL, ForecastService
from .integration import CleanData
from .surveillance import counts_series, expected_and_scale

WEATHER_KEY = {"vector_borne": "mosquito", "waterborne": "flood", "heat": "heat"}


def evidence(c: pd.Series, cfg: RiskSettings, det: DetectionSettings, extra: float | None = None, latest_flag: str | None = None) -> dict:
    """Case-evidence for one district x disease. `c` = weekly counts (NaN = missing)."""
    s = c.copy()
    if extra is not None:
        s = pd.concat([s, pd.Series([float(extra)], index=[s.index[-1] + pd.Timedelta(days=7)])])
    rep = s.dropna()
    if len(rep) < 6:
        return {"E": 0.0, "growth": 0.0, "level_ratio": 1.0, "sustained": 0.0, "recent": 0.0, "prior": 0.0, "confidence": 0.2, "note": "insufficient history"}
    pos = {ts: i for i, ts in enumerate(s.index)}
    last_i = len(s) - 1
    idx_rep = [pos[t] for t in rep.index]
    recent_i = idx_rep[-2:]
    prior_i = idx_rep[-4:-2]
    vals = s.iloc[idx_rep].values
    rec_vals, pri_vals = list(s.iloc[recent_i]), list(s.iloc[prior_i])
    note = None
    exp, _, _ = expected_and_scale(s, idx_rep[-1], det)
    rec, pri = float(np.mean(rec_vals)), float(np.mean(pri_vals))
    if latest_flag == "backlog_artifact" and exp is not None and rec > 1.15 * max(exp, 1.0):
        # a reporting catch-up only restores normal volume: don't let it masquerade as growth
        rec = 1.15 * max(exp, 1.0)
        note = "latest spike treated as reporting backlog (recent level capped near baseline)"
    growth = (rec - pri) / max(pri, 3.0)
    level_ratio = rec / max(exp, 1.0) if exp is not None else 1.0
    inc = sum(1 for a, b in zip(vals[-3:-1], vals[-2:]) if b > a * 1.02)
    g = clip01(growth / cfg.growth_full_at)
    l = clip01((level_ratio - 1.0) / (cfg.level_full_at - 1.0))
    sus = inc / 2.0
    size = clip01(rec / cfg.min_cases_for_confidence)
    recency = 1.0 if idx_rep[-1] == last_i else 0.85 if idx_rep[-1] == last_i - 1 else 0.6
    E = (0.5 * g + 0.3 * l + 0.2 * sus) * (0.2 + 0.8 * size)
    return {"E": float(E), "growth": float(growth), "g": g, "l": l, "sus": sus, "level_ratio": float(level_ratio), "sustained": sus,
            "recent": rec, "prior": pri, "expected": exp, "size": size, "confidence": float(recency * (0.5 + 0.5 * size)),
            "last_reported_week": s.index[idx_rep[-1]].date().isoformat(), "note": note}


def score_formula(E: float, W: float, cfg: RiskSettings) -> float:
    return 100.0 * (cfg.w_evidence * E + cfg.w_weather * W * (cfg.weather_gate + (1 - cfg.weather_gate) * E))


def rank_key(row: dict, density: float):
    """Level, then score rounded to whole points; density only separates districts with the SAME rounded score."""
    return (-row["level_rank"], -round(row["score"]), -density)


def assess(clean: CleanData, weather: dict, latest_anoms: dict, fsvc: ForecastService, cfg: RiskSettings, det: DetectionSettings) -> tuple[dict, dict]:
    t0 = time.time()
    fc = fsvc.get()
    preds = fc["preds"]
    out: dict[int, dict[str, dict]] = {}
    for did in clean.districts.index:
        did = int(did)
        pop = float(clean.districts.at[did, "population"])
        wx = weather.get(did, {})
        out[did] = {}
        for cat in CATEGORIES:
            diseases = [d for d in DISEASES_BY_CAT[cat] if (did, d) in clean.rate]
            per = {}
            for dis in diseases:
                c = counts_series(clean, did, dis)
                flag = (latest_anoms.get((did, dis)) or {}).get("kind")
                per[dis] = evidence(c, cfg, det, latest_flag=flag)
                per[dis]["anomaly"] = flag
            lead = max(per, key=lambda d: per[d]["E"])
            E = per[lead]["E"]
            W = float(wx.get("indices", {}).get(WEATHER_KEY[cat], 0.0))
            W_rng = wx.get("index_range", {}).get(WEATHER_KEY[cat], [W, W])
            score = score_formula(E, W, cfg)

            # ---- forward estimate from the ML forecast
            p = preds.get((did, cat))
            E_fwd, proj_note, proj = E, None, None
            if p is not None:
                tot_recent = sum(max(per[d]["recent"], 0.0) for d in diseases) or 1.0
                E_list = []
                for dis in diseases:
                    share = max(per[dis]["recent"], 0.0) / tot_recent if tot_recent else 1 / len(diseases)
                    c = counts_series(clean, did, dis)
                    flag = (latest_anoms.get((did, dis)) or {}).get("kind")
                    E_list.append(evidence(c, cfg, det, extra=p["cases_next"] * share, latest_flag=flag)["E"])
                # A projection may only add evidence in proportion to OBSERVED case growth. Flat cases => no uplift, so
                # weather-driven model features cannot leapfrog the evidence rule through the forecast back door.
                corroboration = clip01(max(per[lead]["growth"], 0.0) / 0.3)
                E_fwd = min(max(E_list), E + cfg.projection_cap * corroboration)
                proj = {"cases_next": round(p["cases_next"], 1), "cases_lo": round(p["cases_lo"], 1), "cases_hi": round(p["cases_hi"], 1),
                        "rate_next": round(p["rate_next"], 2), "last_rate": round(p["last_rate"], 2), "interval": "80%",
                        "drivers": {k: round(v, 3) for k, v in p["contrib"].items()}, "target_week": fc["target_week"]}
            score_7d = score_formula(E_fwd, W, cfg)
            level, level_7d = level_for(score, cfg), level_for(score_7d, cfg)
            advisory = W >= 0.6 and E < 0.30

            # ---- explanation: where did the points come from?
            ld = per[lead]
            damp = 0.2 + 0.8 * ld.get("size", 0.0)
            factors = []
            name = DISEASE_NAME[lead]
            if ld.get("recent") is not None and "g" in ld:
                factors.append({"group": "case_evidence", "label": f"{name} cases {'up' if ld['growth'] >= 0 else 'down'} {abs(ld['growth']) * 100:.0f}% (last 2 wks vs prior 2: {ld['recent']:.0f} vs {ld['prior']:.0f}/wk)",
                                "points": round(100 * cfg.w_evidence * 0.5 * ld["g"] * damp, 1)})
                factors.append({"group": "case_evidence", "label": f"{name} at {ld['level_ratio']:.1f}x seasonal/recent baseline", "points": round(100 * cfg.w_evidence * 0.3 * ld["l"] * damp, 1)})
                factors.append({"group": "case_evidence", "label": f"{int(round(ld['sus'] * 2))} consecutive weekly rise(s)", "points": round(100 * cfg.w_evidence * 0.2 * ld["sus"] * damp, 1)})
            wpts = 100 * cfg.w_weather * W * (cfg.weather_gate + (1 - cfg.weather_gate) * E)
            wmodel = wx.get("models", {}).get(cat)
            wlabel = f"{wmodel['headline']} — index {W:.2f}" if wmodel else f"Weather index {W:.2f}"
            factors.append({"group": "weather", "label": wlabel + ("" if E >= 0.5 else " — counted at reduced weight: case evidence does not corroborate yet"), "points": round(wpts, 1)})
            if proj:
                factors.append({"group": "projection", "label": f"ML projection: ~{proj['cases_next']:.0f} cases next week ({proj['cases_lo']:.0f}–{proj['cases_hi']:.0f}, 80% interval) vs {sum(max(v.get('recent', 0), 0) for v in per.values()):.0f}/wk now (all {CATEGORY_LABEL[cat].lower()} diseases)",
                                "points": round(score_7d - score, 1)})
            confidence = float(np.clip(ld.get("confidence", 0.4) * (0.7 + 0.3 * (1 - min(p["sigma"] if p else 0.6, 0.6) / 0.6)), 0.05, 1.0))
            out[did][cat] = {
                "score": round(score, 1), "level": level, "score_7d": round(score_7d, 1), "level_7d": level_7d,
                "evidence": round(E, 3), "evidence_7d": round(E_fwd, 3), "weather": round(W, 3), "weather_range": [round(W_rng[0], 3), round(W_rng[1], 3)],
                "data_confidence": round(confidence, 2), "weather_advisory": bool(advisory), "lead_disease": lead,
                "level_rank": ["Normal", "Watch", "High Alert", "Critical"].index(level),
                "detail": {"factors": factors, "diseases": {d: {k: (round(v, 3) if isinstance(v, float) else v) for k, v in per[d].items()} for d in per},
                           "projection": proj, "uncertainty": wx.get("uncertainty"), "spread": [], "weather_model": wx.get("models", {}).get(cat)},
            }
    n_hi = sum(1 for v in out.values() for r in v.values() if r["level_rank"] >= 2)
    n_adv = sum(1 for v in out.values() for r in v.values() if r["weather_advisory"])
    step = trace_step("disease_risk_prediction", t0,
                      f"Scored 28 districts x 3 categories: {n_hi} at High Alert or above; {n_adv} weather-only advisories (not counted as outbreak risk). "
                      f"Evidence weight {int(cfg.w_evidence * 100)}%, weather {int(cfg.w_weather * 100)}% gated by case evidence.",
                      thresholds={"watch": cfg.watch, "high": cfg.high, "critical": cfg.critical})
    return out, step
