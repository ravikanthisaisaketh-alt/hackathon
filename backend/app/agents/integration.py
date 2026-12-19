"""Health Data Integration Agent: turns raw DB rows into one clean, analysis-ready dataset.

Cleaning rules (each counted in the quality report):
- duplicate (district, disease, week) rows -> keep the latest
- negative counts -> treated as missing; counts above the district population -> treated as missing
- weeks with no row at all are *missing*, never zero (a gap is not an absence of disease)
- weather rows with impossible values were already dropped at ingest; coverage gaps are reported
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import District, DistrictAdjacency, WeatherForecast, WeatherObservation, WeeklyCase
from ..timeutil import ist_today
from .common import trace_step


@dataclass
class CleanData:
    districts: pd.DataFrame
    adjacency: dict[int, list[int]]
    weeks: list[pd.Timestamp]
    cases: pd.DataFrame                    # long: district_id, disease, week (Timestamp), cases (float|NaN)
    rate: dict[tuple[int, str], pd.Series]  # (district, disease) -> weekly cases per 100k, indexed by week, NaN = missing
    as_of_week: pd.Timestamp
    wx_obs: pd.DataFrame                   # district_id, date (Timestamp), tmax, tmin, atmax, rain, rh
    wx_fc: pd.DataFrame                    # latest forecast issue: district_id, date, tmax, tmin, atmax, rain, pprob, rh
    ref_date: pd.Timestamp                 # latest observed weather date
    quality: dict = field(default_factory=dict)


def build(db: Session) -> tuple[CleanData, dict]:
    t0 = time.time()
    conn = db.connection()
    d = pd.read_sql(select(District.id, District.code, District.name, District.region, District.population,
                           District.area_km2, District.lat, District.lon), conn).set_index("id", drop=False)
    d["density"] = d["population"] / d["area_km2"]
    adj: dict[int, list[int]] = {i: [] for i in d.index}
    for a, b in db.execute(select(DistrictAdjacency.district_id, DistrictAdjacency.neighbor_id)):
        adj[a].append(b)

    raw = pd.read_sql(select(WeeklyCase.district_id, WeeklyCase.disease_code.label("disease"), WeeklyCase.week_start.label("week"),
                             WeeklyCase.cases, WeeklyCase.report_status, WeeklyCase.id), conn)
    issues = {"duplicates_dropped": 0, "negative_to_missing": 0, "implausible_to_missing": 0}
    raw["week"] = pd.to_datetime(raw["week"])
    n0 = len(raw)
    raw = raw.sort_values("id").drop_duplicates(["district_id", "disease", "week"], keep="last")
    issues["duplicates_dropped"] = n0 - len(raw)
    raw.loc[raw["report_status"] != "reported", "cases"] = np.nan
    neg = raw["cases"] < 0
    issues["negative_to_missing"] = int(neg.sum())
    raw.loc[neg, "cases"] = np.nan
    pop = raw["district_id"].map(d["population"])
    imp = raw["cases"] > pop
    issues["implausible_to_missing"] = int(imp.sum())
    raw.loc[imp, "cases"] = np.nan

    reported = raw[raw["cases"].notna()]
    as_of = reported["week"].max()
    weeks = list(pd.date_range(raw["week"].min(), as_of, freq="7D"))
    diseases = sorted(raw["disease"].unique())
    # full grid: a missing row is NaN, never 0
    idx = pd.MultiIndex.from_product([d.index, diseases, weeks], names=["district_id", "disease", "week"])
    grid = raw.set_index(["district_id", "disease", "week"])["cases"].reindex(idx)
    cases = grid.reset_index()
    rate: dict[tuple[int, str], pd.Series] = {}
    for (did, dis), g in cases.groupby(["district_id", "disease"]):
        rate[(did, dis)] = pd.Series((g["cases"].values / d.at[did, "population"]) * 100_000, index=g["week"].values)

    # ---- weather ----
    obs = pd.read_sql(select(WeatherObservation.district_id, WeatherObservation.date, WeatherObservation.tmax_c.label("tmax"),
                             WeatherObservation.tmin_c.label("tmin"), WeatherObservation.apparent_tmax_c.label("atmax"),
                             WeatherObservation.precip_mm.label("rain"), WeatherObservation.rh_mean_pct.label("rh"))
                      , conn)
    obs["date"] = pd.to_datetime(obs["date"])
    issued = db.scalar(select(func.max(WeatherForecast.issued_date)))
    fc = pd.read_sql(select(WeatherForecast.district_id, WeatherForecast.target_date.label("date"), WeatherForecast.tmax_c.label("tmax"),
                            WeatherForecast.tmin_c.label("tmin"), WeatherForecast.apparent_tmax_c.label("atmax"),
                            WeatherForecast.precip_mm.label("rain"), WeatherForecast.precip_prob_max_pct.label("pprob"),
                            WeatherForecast.rh_mean_pct.label("rh")).where(WeatherForecast.issued_date == issued), conn) if issued else \
        pd.DataFrame(columns=["district_id", "date", "tmax", "tmin", "atmax", "rain", "pprob", "rh"])
    fc["date"] = pd.to_datetime(fc["date"])
    ref = obs["date"].max() if len(obs) else pd.Timestamp(ist_today()) - pd.Timedelta(days=1)

    # ---- quality report ----
    last8 = weeks[-8:]
    q_rows = []
    for did in d.index:
        sub = cases[(cases["district_id"] == did) & (cases["week"].isin(last8))]
        latest = cases[(cases["district_id"] == did) & (cases["week"] == as_of)]
        q_rows.append({"district_id": int(did), "district": d.at[did, "name"],
                       "completeness_8w": round(float(sub["cases"].notna().mean()), 3),
                       "latest_week_reported": bool(latest["cases"].notna().all()),
                       "latest_week_missing_diseases": sorted(latest.loc[latest["cases"].isna(), "disease"].tolist())})
    wx_days = obs[obs["date"] >= ref - pd.Timedelta(days=28)].groupby("district_id").size()
    quality = {
        "cleaning": issues, "districts": q_rows,
        "latest_week_missing_districts": [r["district"] for r in q_rows if not r["latest_week_reported"]],
        "mean_completeness_8w": round(float(np.mean([r["completeness_8w"] for r in q_rows])), 3),
        "weather_days_last_28": {"min": int(wx_days.min()) if len(wx_days) else 0, "max": int(wx_days.max()) if len(wx_days) else 0},
        "forecast_issued": issued.isoformat() if issued else None,
    }
    clean = CleanData(d, adj, weeks, cases, rate, as_of, obs, fc, ref, quality)
    step = trace_step("health_data_integration", t0,
                      f"{len(raw):,} case rows cleaned ({sum(issues.values())} fixes); week of {as_of.date()}; "
                      f"{len(quality['latest_week_missing_districts'])} districts missing the latest report; "
                      f"mean 8-wk completeness {quality['mean_completeness_8w']:.0%}", quality_summary=issues)
    return clean, step
