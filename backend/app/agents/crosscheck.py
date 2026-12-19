"""Cross-checking agents (9.4 #7): independent reviewers that must agree before a high-priority alert is issued.

Three voting agents examine the SAME candidate alert from different angles and return a vote + reasoning:
  data_quality_verifier   is this signal a reporting artifact / tiny-number noise?   (can veto)
  corroboration_verifier  do independent signals (weather, neighbours, related diseases, model) agree?
  challenger              tries to explain the alert away (regression to the mean, seasonal norm, low confidence)
A non-voting capacity_check notes whether hospitals can cope (it raises priority, never validity).

Rule: issue only if the data-quality verifier does not veto AND at least 2 of 3 agree. Otherwise the alert
is held 'under_review' with the reasons, visible to the officer. Every vote is stored with its reasoning so the
decision is traceable.
"""
from __future__ import annotations

import time

from .common import CATEGORY_LABEL, DISEASE_NAME, DISEASES_BY_CAT, trace_step
from .integration import CleanData

LEVELS = ["Normal", "Watch", "High Alert", "Critical"]


def _vote(agent, vote, conf, why, **ev):
    return {"agent": agent, "vote": vote, "confidence": round(conf, 2), "reasoning": why, "evidence": ev}


def data_quality(r: dict, lead_detail: dict) -> dict:
    flag, recent = lead_detail.get("anomaly"), lead_detail.get("recent", 0)
    if flag == "backlog_artifact":
        return _vote("data_quality_verifier", "disagree", 0.9, "The latest jump matches a reporting backlog (previous week under-reported, 2-week total normal). Not treated as a real surge.", anomaly=flag, veto=True)
    if recent < 10:
        return _vote("data_quality_verifier", "disagree", 0.7, f"Only ~{recent:.0f} cases/week: too few for a reliable trend.", recent=recent, veto=True)
    if flag == "reporting_gap" or lead_detail.get("confidence", 1) < 0.7:
        sustained = lead_detail.get("sustained", 0) >= 0.5
        return _vote("data_quality_verifier", "agree" if sustained else "abstain", 0.55 if sustained else 0.4,
                     "Latest week's report is missing; the assessment rests on earlier weeks" + (", which already show a sustained rise." if sustained else " and the rise is not yet sustained."), anomaly=flag)
    if flag == "unconfirmed_spike":
        return _vote("data_quality_verifier", "abstain", 0.5, f"The latest week is a first-time spike ({recent:.0f}/wk) that no other week or neighbouring district confirms yet; counts look plausible but unverified.", anomaly=flag, recent=recent)
    return _vote("data_quality_verifier", "agree", 0.85 if flag == "real_spike" else 0.7,
                 f"Counts are complete and plausible ({recent:.0f}/wk); anomaly status: {flag or 'none flagged'}.", anomaly=flag, recent=recent)


def corroboration(clean: CleanData, did: int, cat: str, risk: dict, weather: dict, r: dict) -> dict:
    signals, notes = 0, []
    w = r["weather"]
    if w >= 0.4:
        signals += 1; notes.append(f"weather hazard index {w:.2f} supports it")
    nb_hot = [clean.districts.at[n, "name"] for n in clean.adjacency.get(did, []) if risk[n][cat]["level_rank"] >= 1]
    if nb_hot:
        signals += 1; notes.append("neighbouring " + ", ".join(nb_hot[:3]) + " also elevated")
    growing = [d for d, v in r["detail"]["diseases"].items() if v.get("growth", 0) > 0.2 and v.get("recent", 0) >= 10]
    if len(growing) >= 2 or (growing and len(DISEASES_BY_CAT[cat]) == 1):
        signals += 1; notes.append("related diseases rising together: " + ", ".join(DISEASE_NAME[g] for g in growing))
    p = r["detail"].get("projection")
    if p and p["rate_next"] > p["last_rate"] * 1.05:
        signals += 1; notes.append("forecast model expects further increase")
    vote = "agree" if signals >= 2 else "abstain" if signals == 1 else "disagree"
    return _vote("corroboration_verifier", vote, 0.45 + 0.15 * signals, (lambda t: t[:1].upper() + t[1:])("; ".join(notes) if notes else "No independent signal (weather, neighbours, related diseases, model) corroborates this."), signals=signals)


def challenger(r: dict, lead_detail: dict) -> dict:
    args = []
    if lead_detail.get("sustained", 0) <= 0.5:
        args.append("rise is not sustained over 3 consecutive weeks (possible one-week noise / regression to the mean)")
    if lead_detail.get("anomaly") == "unconfirmed_spike":
        args.append("the latest week is a first-time spike with no confirmation yet")
    if lead_detail.get("level_ratio", 1) < 1.3:
        args.append(f"level is only {lead_detail.get('level_ratio', 1):.1f}x the seasonal/recent baseline — could be the normal seasonal climb")
    if r["data_confidence"] < 0.4:
        args.append(f"data confidence is low ({r['data_confidence']:.2f})")
    if lead_detail.get("size", 1) < 0.5:
        args.append("small weekly counts")
    if len(args) >= 2:
        return _vote("challenger", "disagree", 0.4 + 0.1 * len(args), "Could plausibly be explained away: " + "; ".join(args) + ".", counterarguments=args)
    return _vote("challenger", "agree", 0.7, ("Tried to explain it away but could not: " + "; ".join(args)) if args else "Tried to explain it away (noise, seasonality, low confidence) and could not.", counterarguments=args)


def run(clean: CleanData, risk: dict, weather: dict, demand: dict) -> tuple[dict, dict]:
    t0 = time.time()
    out: dict[tuple[int, str], dict] = {}
    held = 0
    for did, cats in risk.items():
        for cat, r in cats.items():
            rank = max(r["level_rank"], LEVELS.index(r["level_7d"]))
            if rank < 2:
                continue
            ld = r["detail"]["diseases"][r["lead_disease"]]
            votes = [data_quality(r, ld), corroboration(clean, did, cat, risk, weather, r), challenger(r, ld)]
            veto = any(v["evidence"].get("veto") for v in votes if v["vote"] == "disagree")
            agrees = sum(v["vote"] == "agree" for v in votes)
            issued = (not veto) and agrees >= 2
            reasons = [v["reasoning"] for v in votes if v["vote"] != "agree"]
            cap = demand.get(did, {})
            capacity = {"agent": "capacity_check", "gap_level": cap.get("gap_level", "none"),
                        "note": ("Projected hospital shortfall — prioritise." if cap.get("gap_level") == "shortfall" else "Capacity looks adequate for the projected demand." if cap else "No capacity data.")}
            out[(did, cat)] = {"issued": issued, "agrees": agrees, "veto": veto, "votes": votes, "capacity": capacity,
                               "consensus": "issued" if issued else "held for review", "hold_reasons": [] if issued else reasons}
            held += 0 if issued else 1
    n = len(out)
    step = trace_step("cross_check", t0, f"{n} high-priority candidate(s) reviewed by 3 independent verifiers: {n - held} issued, {held} held for review "
                      "(rule: no data-quality veto and >=2 of 3 agree)")
    return out, step
