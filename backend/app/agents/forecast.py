"""Forward case forecasting (shared by the Risk and Demand agents): one XGBoost model per risk category.

Target: next surveillance week's cases per 100k (log1p), for the category (sum of its diseases).
Features (all known at prediction time):
  recent cases (last 4 weeks), short-term trend, seasonal expectation for the target week (same weeks in
  earlier years), weather (this week; lagged 2-5 week rain; next week observed+forecast), coarse region.
Deliberately NOT a feature: population density (the spec makes it a tie-breaker only).

Explainability: XGBoost's per-prediction contributions (SHAP-style, log scale) are summed into factor groups
so the UI can say "recent cases +0.31, season -0.08, weather +0.05".
Honesty: we report holdout error against a naive persistence baseline; for training, "next-week weather" is
the observed weather (standard practice) whereas at prediction time it is observed+forecast.
"""
from __future__ import annotations

import threading
import time

import numpy as np
import pandas as pd
import xgboost as xgb

from .common import CATEGORIES, DISEASES_BY_CAT, trace_step
from .integration import CleanData

GROUPS = {
    "recent_cases": ["r0", "r1", "r2", "r3"],
    "trend": ["growth2"],
    "season": ["seasonal_next"],
    "weather": ["rain_w0", "rain_lag25", "tmean_w0", "tmax_w0", "heat_days_w0", "rain_next", "tmax_next", "heat_days_next"],
    "region": ["region"],
}
FEATURES = [f for g in GROUPS.values() for f in g]
GROUP_LABEL = {"recent_cases": "recent case counts", "trend": "short-term case trend", "season": "seasonal pattern",
               "weather": "weather (rain/heat)", "region": "regional baseline"}
HOLDOUT_WEEKS = 16
REGION_CODE = {"Uttarandhra": 0, "Coastal Andhra": 1, "Rayalaseema": 2}


def category_rates(clean: CleanData) -> dict[str, pd.DataFrame]:
    out = {}
    for cat in CATEGORIES:
        cols = {}
        for did in clean.districts.index:
            parts = [clean.rate[(did, d)] for d in DISEASES_BY_CAT[cat] if (did, d) in clean.rate]
            df = pd.concat(parts, axis=1)
            s = df.sum(axis=1, min_count=len(parts))     # any disease missing => the category week is missing
            cols[did] = s
        out[cat] = pd.DataFrame(cols)
    return out


def weekly_weather(clean: CleanData) -> dict[int, pd.DataFrame]:
    obs = clean.wx_obs[["district_id", "date", "tmax", "tmin", "rain"]]
    fc = clean.wx_fc[["district_id", "date", "tmax", "tmin", "rain"]]
    allw = pd.concat([obs, fc[~fc.set_index(["district_id", "date"]).index.isin(obs.set_index(["district_id", "date"]).index)]])
    allw["week"] = allw["date"] - pd.to_timedelta(allw["date"].dt.day_of_week, unit="D")
    allw["tmean"] = (allw["tmax"] + allw["tmin"]) / 2
    allw["hot"] = (allw["tmax"] >= 40).astype(float)
    g = allw.groupby(["district_id", "week"]).agg(n=("date", "count"), rain=("rain", "sum"), tmax=("tmax", "mean"), tmean=("tmean", "mean"), hot=("hot", "sum"))
    g.loc[g["n"] < 5, ["rain", "tmax", "tmean", "hot"]] = np.nan
    scale = 7.0 / g["n"].clip(lower=1)
    g["rain"] *= scale
    g["hot"] *= scale
    return {int(did): g.xs(did, level="district_id") for did in g.index.get_level_values(0).unique()}


def build_features(rate: pd.Series, wx: pd.DataFrame, region: int, weeks: pd.DatetimeIndex) -> pd.DataFrame:
    n = len(weeks)
    r = np.log1p(rate.reindex(weeks).ffill(limit=2))
    raw = rate.reindex(weeks)
    w = wx.reindex(weeks.append(pd.DatetimeIndex([weeks[-1] + pd.Timedelta(days=7)])))
    rain = w["rain"]
    f = pd.DataFrame(index=weeks)
    for k in range(4):
        f[f"r{k}"] = r.shift(k)
    f["growth2"] = np.log1p(raw.ffill(limit=2).rolling(2).mean()) - np.log1p(raw.ffill(limit=2).shift(2).rolling(2).mean())
    # seasonal expectation of NEXT week from earlier years (+-1 week around same week, 1 and 2 years back)
    lograw = np.log1p(raw)
    seas = []
    for yrs in (1, 2):
        for off in (-1, 0, 1):
            seas.append(lograw.shift(52 * yrs - 1 - off))   # value at (i+1) - 52*yrs + off
    f["seasonal_next"] = pd.concat(seas, axis=1).mean(axis=1, skipna=True)
    f["rain_w0"], f["tmean_w0"], f["tmax_w0"], f["heat_days_w0"] = rain.iloc[:n].values, w["tmean"].iloc[:n].values, w["tmax"].iloc[:n].values, w["hot"].iloc[:n].values
    f["rain_lag25"] = pd.Series(rain.iloc[:n].values, index=weeks).shift(2).rolling(4).mean()
    f["rain_next"], f["tmax_next"], f["heat_days_next"] = rain.iloc[1:n + 1].values, w["tmax"].iloc[1:n + 1].values, w["hot"].iloc[1:n + 1].values
    f["region"] = region
    f["y"] = np.log1p(raw.shift(-1))
    return f


class ForecastService:
    """Trains per-category models once per pipeline run and serves cached predictions (thread-safe)."""

    def __init__(self, clean: CleanData, cutoff_weeks: int = 0):
        self.clean, self.cutoff = clean, cutoff_weeks
        self._lock = threading.Lock()
        self._result: dict | None = None
        self.models: dict = {}      # category -> fitted model (kept for backtesting)
        self.features: dict = {}    # category -> feature frame over ALL weeks (incl. label y and week)
        self.asof: pd.Timestamp | None = None

    def get(self) -> dict:
        with self._lock:
            if self._result is None:
                self._result = self._fit_predict()
            return self._result

    def _fit_predict(self) -> dict:
        t0 = time.time()
        clean = self.clean
        weeks = pd.DatetimeIndex(clean.weeks)          # features always span all weeks
        asof = weeks[-1 - self.cutoff]                  # the "present" for this fit: nothing after it is used for training
        self.asof = asof
        rates, wxw = category_rates(clean), weekly_weather(clean)
        pop = clean.districts["population"]
        preds: dict[tuple[int, str], dict] = {}
        card: dict[str, dict] = {}
        for cat in CATEGORIES:
            frames = []
            for did in clean.districts.index:
                if int(did) not in wxw:
                    continue
                f = build_features(rates[cat][did], wxw[int(did)], REGION_CODE.get(clean.districts.at[did, "region"], 1), weeks)
                f["district_id"] = did
                frames.append(f)
            F = pd.concat(frames)
            F["week"] = F.index
            self.features[cat] = F
            lab = F.dropna(subset=["y"])
            lab = lab[lab["r0"].notna() & (lab["week"] + pd.Timedelta(days=7) <= asof)]   # label week must not be after `asof`
            split = asof - pd.Timedelta(weeks=HOLDOUT_WEEKS)
            tr, va = lab[lab["week"] < split], lab[lab["week"] >= split]
            params = dict(n_estimators=300, max_depth=4, learning_rate=0.05, subsample=0.8, colsample_bytree=0.8, min_child_weight=3,
                          random_state=0, n_jobs=2, tree_method="hist")
            m_val = xgb.XGBRegressor(**params).fit(tr[FEATURES], tr["y"])
            pv = m_val.predict(va[FEATURES])
            resid = va["y"].values - pv
            sigma = float(np.std(resid)) if len(resid) > 5 else 0.5
            mae_model = float(np.mean(np.abs(np.expm1(pv) - np.expm1(va["y"]))))
            mae_naive = float(np.mean(np.abs(np.expm1(va["r0"]) - np.expm1(va["y"]))))
            ss_res, ss_tot = float(np.sum(resid ** 2)), float(np.sum((va["y"] - va["y"].mean()) ** 2))
            card[cat] = {"train_rows": int(len(tr)), "holdout_rows": int(len(va)), "holdout_weeks": HOLDOUT_WEEKS,
                         "mae_per_100k_model": round(mae_model, 3), "mae_per_100k_persistence": round(mae_naive, 3),
                         "r2_log": round(1 - ss_res / ss_tot, 3) if ss_tot else None, "residual_sigma_log": round(sigma, 3)}
            model = xgb.XGBRegressor(**params).fit(lab[FEATURES], lab["y"])
            self.models[cat] = model
            last = F[F["week"] == asof].set_index("district_id")
            X = last[FEATURES].astype(float)
            pred_log = model.predict(X)
            contrib = model.get_booster().predict(xgb.DMatrix(X), pred_contribs=True)
            names = FEATURES + ["bias"]
            for j, did in enumerate(X.index):
                c = dict(zip(names, contrib[j]))
                groups = {g: float(sum(c[f] for f in fs)) for g, fs in GROUPS.items()}
                rate_next = float(np.expm1(pred_log[j]))
                lo, hi = float(np.expm1(pred_log[j] - 1.2816 * sigma)), float(np.expm1(pred_log[j] + 1.2816 * sigma))
                last_rate = rates[cat][did].loc[:asof].dropna()
                preds[(int(did), cat)] = {
                    "rate_next": max(rate_next, 0.0), "rate_lo": max(lo, 0.0), "rate_hi": max(hi, 0.0),
                    "cases_next": max(rate_next, 0.0) * pop[did] / 1e5, "cases_lo": max(lo, 0.0) * pop[did] / 1e5, "cases_hi": max(hi, 0.0) * pop[did] / 1e5,
                    "last_rate": float(last_rate.iloc[-1]) if len(last_rate) else 0.0, "contrib": groups, "sigma": sigma}
        step = trace_step("forecast_models", t0, "XGBoost per category: " + "; ".join(
            f"{k} holdout MAE {v['mae_per_100k_model']} vs persistence {v['mae_per_100k_persistence']} /100k (R2 {v['r2_log']})" for k, v in card.items()), model_card=card)
        return {"preds": preds, "card": card, "step": step, "target_week": (asof + pd.Timedelta(days=7)).date().isoformat()}
