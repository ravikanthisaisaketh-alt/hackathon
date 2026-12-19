"""Hospital readiness scoring (task 6) — a transparent, rule-based 0-100 score.

Why rule-based: DMHOs must be able to see *why* a facility scores low. Every weight and threshold is a
named constant below and is returned by `ASSUMPTIONS` so the UI can display it.

Component scores are 0-100 via linear ramps between a "bad" and a "good" anchor. Components with no
data are excluded and the remaining weights are renormalised (and the gap is flagged, not hidden).
"""
from __future__ import annotations

from dataclasses import dataclass

from ..reference import SUPPLY_ITEMS

WEIGHTS = {"beds": 0.30, "icu": 0.15, "staff": 0.20, "supplies": 0.25, "equipment": 0.10}

# (score = 0 at `bad`, 100 at `good`, linear between)
BED_FREE_FRACTION = (0.05, 0.30)       # share of general beds free
ICU_FREE_FRACTION = (0.05, 0.30)
STAFF_PRESENT_FRACTION = (0.50, 0.90)  # present / sanctioned
DOCTOR_WEIGHT_IN_STAFF = 0.6           # doctors vs nurses within the staff component
SUPPLY_DAYS_COVER = (2.0, 14.0)        # days of stock at current use
SUPPLY_LOW_DAYS = 7.0                  # flagged "low stock" below this
SUPPLY_CRITICAL_DAYS = 3.0             # any item below this caps the band at "Strained"
SUPPLY_MIN_BLEND = 0.5                 # supplies = (1-b)*mean(items) + b*worst item, so one stock-out cannot hide
VENT_FREE_FRACTION = (0.0, 0.30)
OXYGEN_CYLINDERS_PER_BED = 0.10        # target: >=1 spare cylinder per 10 general beds

BAND_READY = 75
BAND_STRAINED = 50

ASSUMPTIONS = [
    f"Score = weighted mean of components: " + ", ".join(f"{k} {int(v*100)}%" for k, v in WEIGHTS.items()) + ".",
    f"Beds / ICU: 100 when >= {int(BED_FREE_FRACTION[1]*100)}% free, 0 when <= {int(BED_FREE_FRACTION[0]*100)}% free.",
    f"Staff: 100 when >= {int(STAFF_PRESENT_FRACTION[1]*100)}% of sanctioned posts present, 0 at <= {int(STAFF_PRESENT_FRACTION[0]*100)}% "
    f"(doctors weighted {int(DOCTOR_WEIGHT_IN_STAFF*100)}%, nurses {int((1-DOCTOR_WEIGHT_IN_STAFF)*100)}%).",
    f"Supplies: each tracked item scores 100 at >= {SUPPLY_DAYS_COVER[1]:.0f} days of cover, 0 at <= {SUPPLY_DAYS_COVER[0]:.0f}; "
    f"items under {SUPPLY_LOW_DAYS:.0f} days are flagged as low stock. The component blends the average item "
    f"({int((1-SUPPLY_MIN_BLEND)*100)}%) with the worst item ({int(SUPPLY_MIN_BLEND*100)}%) so a single stock-out is not averaged away.",
    f"Equipment: ventilators free (100 at >= {int(VENT_FREE_FRACTION[1]*100)}% free) and oxygen cylinders "
    f"(target {OXYGEN_CYLINDERS_PER_BED:.2f} spare per general bed).",
    f"Band cap: any tracked item with under {SUPPLY_CRITICAL_DAYS:.0f} days of cover prevents a 'Ready' band regardless of score.",
    f"Bands: Ready >= {BAND_READY}, Strained {BAND_STRAINED}-{BAND_READY - 1}, Overstretched < {BAND_STRAINED}.",
    "Components with no reported data are excluded and the remaining weights renormalised; the gap is flagged.",
    "Current-demand-driven shortfalls (predicted cases vs capacity) arrive with the demand forecasting agent (Sprint 3).",
]


def band(score: float | None) -> str | None:
    if score is None:
        return None
    return "Ready" if score >= BAND_READY else "Strained" if score >= BAND_STRAINED else "Overstretched"


def ramp(x: float, bad: float, good: float) -> float:
    if good == bad:
        return 100.0
    return max(0.0, min(100.0, (x - bad) / (good - bad) * 100.0))


@dataclass
class StatusIn:
    general_beds_total: int
    general_beds_occupied: int
    icu_beds_total: int | None = None
    icu_beds_occupied: int | None = None
    ventilators_total: int | None = None
    ventilators_in_use: int | None = None
    oxygen_cylinders_available: int | None = None
    doctors_sanctioned: int | None = None
    doctors_present: int | None = None
    nurses_sanctioned: int | None = None
    nurses_present: int | None = None


def days_of_cover(stock: float, daily_use: float) -> float | None:
    """None = effectively unlimited (no consumption reported)."""
    if daily_use <= 0:
        return None
    return stock / daily_use


def score_facility(status: StatusIn | None, supplies: list[tuple[str, float, float]]) -> dict:
    """supplies: [(item_code, stock_units, avg_daily_use)]. Returns score/band/components/flags."""
    comps: dict[str, float | None] = {k: None for k in WEIGHTS}
    flags: list[str] = []
    detail: dict = {}

    if status is None:
        return {"score": None, "band": None, "components": comps, "flags": ["No status report on file"], "detail": detail}

    # beds
    if status.general_beds_total > 0:
        free = 1 - status.general_beds_occupied / status.general_beds_total
        comps["beds"] = ramp(free, *BED_FREE_FRACTION)
        detail["bed_occupancy"] = round(1 - free, 3)
        if free <= BED_FREE_FRACTION[0] + 0.05:
            flags.append(f"General beds {round((1 - free) * 100)}% occupied")
    # ICU
    if status.icu_beds_total and status.icu_beds_occupied is None:
        flags.append("ICU occupancy not reported")          # unknown is not "empty": the ICU part of the score is left out, not set to 100% free
    elif status.icu_beds_total:
        free = 1 - status.icu_beds_occupied / status.icu_beds_total
        comps["icu"] = ramp(free, *ICU_FREE_FRACTION)
        detail["icu_occupancy"] = round(1 - free, 3)
        if free <= ICU_FREE_FRACTION[0] + 0.05:
            flags.append(f"ICU {round((1 - free) * 100)}% occupied")
    elif status.icu_beds_total == 0:
        flags.append("No ICU beds")
    # staff
    parts = []
    if status.doctors_sanctioned and status.doctors_present is not None:
        parts.append((DOCTOR_WEIGHT_IN_STAFF, status.doctors_present / status.doctors_sanctioned))
    if status.nurses_sanctioned and status.nurses_present is not None:
        parts.append((1 - DOCTOR_WEIGHT_IN_STAFF, status.nurses_present / status.nurses_sanctioned))
    if (status.doctors_sanctioned and status.doctors_present is None) or (status.nurses_sanctioned and status.nurses_present is None):
        flags.append("Staff attendance not fully reported")
    if parts:
        w = sum(p[0] for p in parts)
        frac = sum(p[0] * p[1] for p in parts) / w
        comps["staff"] = ramp(frac, *STAFF_PRESENT_FRACTION)
        detail["staff_present_fraction"] = round(frac, 3)
        if frac < STAFF_PRESENT_FRACTION[0] + 0.15:
            flags.append(f"Staffing at {round(frac * 100)}% of sanctioned posts")
    # supplies
    if supplies:
        item_scores, low = [], []
        for code, stock, use in supplies:
            doc = days_of_cover(stock, use)
            item_scores.append(100.0 if doc is None else ramp(doc, *SUPPLY_DAYS_COVER))
            if doc is not None and doc < SUPPLY_LOW_DAYS:
                low.append(f"{SUPPLY_ITEMS[code].name if code in SUPPLY_ITEMS else code} ({doc:.1f} d)")
        comps["supplies"] = (1 - SUPPLY_MIN_BLEND) * (sum(item_scores) / len(item_scores)) + SUPPLY_MIN_BLEND * min(item_scores)
        detail["low_stock_items"] = low
        if low:
            flags.append("Low stock: " + ", ".join(low))
    else:
        flags.append("No supply report on file")
    # equipment
    eq = []
    if status.ventilators_total and status.ventilators_in_use is not None:
        eq.append(ramp(1 - status.ventilators_in_use / status.ventilators_total, *VENT_FREE_FRACTION))
    if status.oxygen_cylinders_available is not None and status.general_beds_total > 0:
        eq.append(ramp(status.oxygen_cylinders_available / (status.general_beds_total * OXYGEN_CYLINDERS_PER_BED), 0.0, 1.0))
    if eq:
        comps["equipment"] = sum(eq) / len(eq)

    critical = [c for c, st, u in supplies if (d := days_of_cover(st, u)) is not None and d < SUPPLY_CRITICAL_DAYS]
    used = {k: v for k, v in comps.items() if v is not None}
    wsum = sum(WEIGHTS[k] for k in used)
    score = round(sum(WEIGHTS[k] * v for k, v in used.items()) / wsum, 1) if wsum else None
    b = band(score)
    if critical and b == "Ready":
        b = "Strained"
        flags.append("Band capped at Strained: imminent stock-out")
    return {
        "score": score, "band": b,
        "components": {k: (round(v, 1) if v is not None else None) for k, v in comps.items()},
        "flags": flags, "detail": detail,
    }
