"""Disease Surveillance + Anomaly Detection Agent (9.3 task 3 / 9.4 #3).

For each district x disease and each of the last few weeks it asks: is this count unusual compared with
(a) the previous 8 weeks and (b) the same season in earlier years?  Then, crucially, WHY is it unusual:

  reporting_gap      no report, or a district-wide collapse across several diseases  -> data problem
  under_reported /   a low week immediately followed by a catch-up jump whose 2-week total looks normal
  backlog_artifact                                                                  -> data problem
  real_spike         high AND sustained (previous week also elevated) or corroborated by a neighbour
  unconfirmed_spike  high for one week only, nothing corroborating                  -> wait / verify
  elevated           moderately above expectation

Statistics are robust (median/MAD, Poisson-with-overdispersion floor) so one bad week doesn't poison the baseline.
All thresholds are configurable (AppConfig 'detection').
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from .common import DISEASE_NAME, DetectionSettings, trace_step
from .integration import CleanData

REAL_KINDS = ("real_spike", "unconfirmed_spike", "elevated")


def counts_series(clean: CleanData, did: int, dis: str) -> pd.Series:
    return (clean.rate[(did, dis)] * clean.districts.at[did, "population"] / 100_000).round()


def expected_and_scale(c: pd.Series, i: int, cfg: DetectionSettings) -> tuple[float | None, float, float | None]:
    """Baseline expectation (counts) for position i, its scale, and the seasonal component if any."""
    prev = c.iloc[max(0, i - cfg.window_weeks):i].dropna()
    if len(prev) < 4:
        return None, 1.0, None
    local = float(prev.median())
    mad = float(np.median(np.abs(prev - local))) * 1.4826
    seas_vals = []
    for yrs in (1, 2):
        j = i - 52 * yrs
        if j - 2 >= 0:
            seas_vals += list(c.iloc[j - 2:j + 3].dropna())
    seasonal = float(np.mean(seas_vals)) if len(seas_vals) >= 4 else None
    exp = 0.5 * local + 0.5 * seasonal if seasonal is not None else local
    sd = max(mad, float(np.sqrt(max(exp, 0) + (0.25 * exp) ** 2)), 1.0)
    return exp, sd, seasonal


def detect(clean: CleanData, cfg: DetectionSettings) -> tuple[list[dict], list[dict], dict, dict]:
    t0 = time.time()
    n = len(clean.weeks)
    positions = list(range(max(cfg.window_weeks + 1, n - cfg.recent_weeks), n))
    diseases = sorted({k[1] for k in clean.rate})
    counts = {k: counts_series(clean, *k) for k in clean.rate}
    # per (district, week-position) how many diseases are missing/low => district-wide reporting problem
    exp_cache: dict[tuple, tuple] = {}
    for (did, dis), c in counts.items():
        for i in positions + [p - 1 for p in positions]:
            exp_cache[(did, dis, i)] = expected_and_scale(c, i, cfg)

    def is_low(did, dis, i, frac):
        x = counts[(did, dis)].iloc[i]
        e, _, _ = exp_cache.get((did, dis, i), (None, 1, None))
        if np.isnan(x):
            return True
        return e is not None and e >= cfg.min_cases and x < frac * e

    anomalies: dict[tuple, dict] = {}
    for did in clean.districts.index:
        name = clean.districts.at[did, "name"]
        for i in positions:
            wk = clean.weeks[i].date()
            n_low = sum(is_low(did, d, i, cfg.gap_low_frac) for d in diseases)
            district_wide = n_low >= 3
            for dis in diseases:
                c = counts[(did, dis)]
                x = c.iloc[i]
                e, sd, seas = exp_cache[(did, dis, i)]
                key = (did, dis, i)
                dn = DISEASE_NAME[dis]
                if np.isnan(x):
                    anomalies[key] = {"kind": "reporting_gap", "z": None, "observed": None, "expected": e, "confidence": 0.95,
                                      "explanation": f"{name}: no {dn} report for the week of {wk}" + (" (district-wide outage: other diseases also missing)" if district_wide else "") + ". Treated as missing, not zero."}
                    continue
                if e is None:
                    continue
                z = float((x - e) / sd)
                ratio = float(x / max(e, 1.0))
                if district_wide and x < cfg.gap_low_frac * e and e >= cfg.min_cases:
                    anomalies[key] = {"kind": "reporting_gap", "z": z, "observed": float(x), "expected": e, "confidence": 0.8,
                                      "explanation": f"{name}: {dn} only {int(x)} vs ~{e:.0f} expected, and {n_low} diseases dropped together — more likely a reporting problem than a real fall in cases."}
                    continue
                # backlog artifact: previous week was low, this week jumps, combined total looks normal
                if i - 1 >= 0 and z >= cfg.z_watch:
                    xp = c.iloc[i - 1]
                    ep, _, _ = exp_cache.get((did, dis, i - 1), (None, 1, None))
                    if not np.isnan(xp) and ep is not None and ep >= cfg.min_cases and xp < cfg.backlog_low_frac * ep and 0.6 * 2 * e <= (x + xp) <= 2.0 * 2 * e:
                        anomalies[key] = {"kind": "backlog_artifact", "z": z, "observed": float(x), "expected": e, "confidence": 0.85,
                                          "explanation": f"{name}: {dn} jumped to {int(x)} (z={z:.1f}) but the previous week was only {int(xp)} vs ~{ep:.0f} expected; the 2-week total ({int(x + xp)}) is about normal — likely a reporting backlog catch-up, not a real surge."}
                        pk = (did, dis, i - 1)
                        anomalies[pk] = {"kind": "under_reported", "z": None, "observed": float(xp), "expected": ep, "confidence": 0.8,
                                         "explanation": f"{name}: {dn} for the week of {clean.weeks[i - 1].date()} looks under-reported ({int(xp)} vs ~{ep:.0f}); the shortfall appears in the following week."}
                        continue
                # previous week looks under-reported and this week recovered to normal-or-above: flag the low week even
                # when the recovery itself is not a big spike
                if i - 1 >= 0 and z < cfg.z_watch and x >= 0.8 * e:
                    xp = c.iloc[i - 1]
                    ep, _, _ = exp_cache.get((did, dis, i - 1), (None, 1, None))
                    pk = (did, dis, i - 1)
                    if not np.isnan(xp) and ep is not None and ep >= cfg.min_cases and xp < cfg.backlog_low_frac * ep and pk not in anomalies:
                        anomalies[pk] = {"kind": "under_reported", "z": None, "observed": float(xp), "expected": ep, "confidence": 0.7,
                                         "explanation": f"{name}: {dn} for the week of {clean.weeks[i - 1].date()} looks under-reported ({int(xp)} vs ~{ep:.0f}); the following week recovered ({int(x)})."}
                if z >= cfg.z_alert and x >= cfg.min_cases and ratio >= cfg.min_ratio:
                    prev_z = None
                    if i - 1 >= 0:
                        ep, sdp, _ = exp_cache.get((did, dis, i - 1), (None, 1, None))
                        xp = c.iloc[i - 1]
                        if ep is not None and not np.isnan(xp):
                            prev_z = (xp - ep) / sdp
                    sustained = prev_z is not None and prev_z >= cfg.z_watch
                    anomalies[key] = {"kind": "real_spike" if sustained else "unconfirmed_spike", "z": z, "observed": float(x), "expected": e,
                                      "confidence": 0.85 if sustained else 0.55,
                                      "explanation": f"{name}: {dn} {int(x)} cases vs ~{e:.0f} expected ({ratio:.1f}x, z={z:.1f})" + (", elevated for 2+ consecutive weeks." if sustained else ", first week above threshold — awaiting confirmation.")}
                elif z >= cfg.z_watch and x >= cfg.min_cases / 2:
                    anomalies[key] = {"kind": "elevated", "z": z, "observed": float(x), "expected": e, "confidence": 0.5,
                                      "explanation": f"{name}: {dn} moderately above expectation ({int(x)} vs ~{e:.0f}, z={z:.1f})."}

    # neighbour corroboration: promote an unconfirmed spike if an adjacent district is also elevated for the same disease/week
    for (did, dis, i), a in list(anomalies.items()):
        if a["kind"] == "unconfirmed_spike":
            for nb in clean.adjacency.get(did, []):
                b = anomalies.get((nb, dis, i))
                if b and b["kind"] in REAL_KINDS:
                    a.update(kind="real_spike", confidence=0.75,
                             explanation=a["explanation"].replace("awaiting confirmation.", f"corroborated by neighbouring {clean.districts.at[nb, 'name']}."))
                    break

    rows = []
    for (did, dis, i), a in anomalies.items():
        rows.append({"district_id": int(did), "disease": dis, "week_start": clean.weeks[i].date(), **a, "pos": i})

    # latest-week signal lookup used by the risk + cross-check agents
    last_i = n - 1
    latest: dict[tuple[int, str], dict] = {}
    for r in rows:
        if r["pos"] >= last_i - 1:
            prev = latest.get((r["district_id"], r["disease"]))
            if prev is None or r["pos"] >= prev["pos"]:
                latest[(r["district_id"], r["disease"])] = r

    # geographic clusters (latest week, same disease, >=2 touching districts)
    clusters = []
    for dis in diseases:
        hot = {r["district_id"] for r in rows if r["disease"] == dis and r["pos"] == last_i and r["kind"] in ("real_spike", "unconfirmed_spike")}
        seen: set[int] = set()
        for s in hot:
            if s in seen:
                continue
            comp, stack = set(), [s]
            while stack:
                u = stack.pop()
                if u in comp:
                    continue
                comp.add(u)
                stack += [v for v in clean.adjacency.get(u, []) if v in hot]
            seen |= comp
            if len(comp) >= 2:
                clusters.append({"disease": dis, "districts": sorted(int(x) for x in comp),
                                 "names": sorted(clean.districts.at[x, "name"] for x in comp)})

    kinds = pd.Series([r["kind"] for r in rows]).value_counts().to_dict() if rows else {}
    step = trace_step("disease_surveillance_anomaly", t0,
                      f"Scanned {len(counts)} district-disease series over {len(positions)} weeks: " +
                      (", ".join(f"{v} {k.replace('_', ' ')}" for k, v in kinds.items()) or "no anomalies") + f"; {len(clusters)} geographic cluster(s)",
                      thresholds={"z_watch": cfg.z_watch, "z_alert": cfg.z_alert, "min_cases": cfg.min_cases}, counts=kinds)
    return rows, clusters, latest, step
