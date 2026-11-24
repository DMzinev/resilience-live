"""Multi-crew & budget-constrained regional repair scheduler (WP2).

Schedules flood-damaged road/bridge sections across 1..10 parallel crews with optional
budget cap, hospital-first priority, and custom (B, C, A) weights on pre-scored priority units.
"""
from __future__ import annotations

import heapq
import json
from functools import lru_cache
from typing import Any

from . import config


@lru_cache(maxsize=2)
def _load_priority_data(region: str) -> dict[str, Any]:
    if region != "gabrovo":
        raise ValueError(f"No precomputed priority unit catalogue for region '{region}'.")
    path = config.ROOT / "data" / "gabrovo_priority.json"
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _norm_weights(weights: dict[str, float] | None) -> tuple[float, float, float]:
    raw = weights or {}
    b = max(0.0, float(raw.get("b", 0.4)))
    c = max(0.0, float(raw.get("c", 0.4)))
    a = max(0.0, float(raw.get("a", 0.2)))
    s = b + c + a
    if s <= 0.0:
        return 0.4, 0.4, 0.2
    return b / s, c / s, a / s


def _integrated_harm(
    sequence_rows: list[dict[str, Any]],
    unit_raw_harm: dict[str, float],
    total_harm: float,
) -> float:
    """Exact step-function integral of normalized remaining harm over [0, finish_day] (Bruneau 2003)."""
    if total_harm <= 0.0 or not sequence_rows:
        return 0.0
    area = 0.0
    prev_t = 0.0
    rem_harm = total_harm
    prev_h = 1.0
    for row in sorted(sequence_rows, key=lambda r: (r["end_day"], r["step"])):
        end_day = float(row["end_day"])
        if end_day > prev_t:
            area += (end_day - prev_t) * prev_h
            prev_t = end_day
        rem_harm = max(0.0, rem_harm - unit_raw_harm.get(row["unit"], 0.0))
        prev_h = rem_harm / total_harm
    return area


def plan_repairs(
    *,
    region: str = "gabrovo",
    crews: int = 1,
    budget_eur: float | None = None,
    hospitals_first: bool = False,
    weights: dict[str, float] | None = None,
    priority_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a parallel multi-crew repair schedule and remaining-harm curve."""
    if not (1 <= crews <= 10):
        raise ValueError("crews must be between 1 and 10.")
    if budget_eur is not None and budget_eur < 0:
        raise ValueError("budget_eur must be non-negative.")

    data = priority_data if priority_data is not None else _load_priority_data(region)
    units = data.get("units") or []
    wb, wc, wa = _norm_weights(weights)

    if not units:
        return {
            "region": data.get("region_key", region),
            "crews": crews,
            "budget_eur": budget_eur,
            "hospitals_first": hospitals_first,
            "weights": {"b": round(wb, 4), "c": round(wc, 4), "a": round(wa, 4)},
            "totals": {
                "total_units": 0,
                "funded_units": 0,
                "deferred_count": 0,
                "deferred_cost_eur": 0,
                "total_funded_cost_eur": 0,
                "sequential_days": 0.0,
                "finish_day": 0.0,
                "speedup_vs_single_crew": 1.0,
                "hospitals_fully_restored": True,
                "hospital_share_restored_pct": 100.0,
                "days_to_restore_all_hospitals": 0.0,
                "integrated_harm_days": 0.0,
                "single_crew_integrated_harm_days": 0.0,
                "resilience_gain_pct": 0.0,
                "residual_unfunded_harm_share": 0.0,
            },
            "deferred_units": [],
            "sequence": [],
            "harm_curve": [{"day": 0.0, "harm": 1.0}],
        }

    mean_cost = max(1e-6, sum(float(u.get("cost_eur") or 0) for u in units) / len(units))
    mean_time = max(1e-6, sum(float(u.get("time_days") or 0) for u in units) / len(units))
    is_default_weights = abs(wb - 0.4) < 1e-6 and abs(wc - 0.4) < 1e-6 and abs(wa - 0.2) < 1e-6

    scored: list[tuple[dict[str, Any], float]] = []
    for idx, u in enumerate(units, start=1):
        cost_eur = float(u.get("cost_eur") or 0.0)
        time_days = float(u.get("time_days") or 0.0)
        effort = max(1e-6, 0.5 * (cost_eur / mean_cost) + 0.5 * (time_days / mean_time))
        gain = wb * float(u.get("share_b") or 0.0) + wc * float(u.get("share_c") or 0.0) + wa * float(u.get("share_a") or 0.0)
        scored.append((u, gain / effort))

    def _sort_key(pair: tuple[dict[str, Any], float]):
        u, f_val = pair
        g_step = int(u.get("greedy_step") or 10**9)
        hosp = float(u.get("share_c") or 0.0) > 0.0
        if hospitals_first:
            return (not hosp, -round(f_val, 8), g_step)
        if is_default_weights:
            return (g_step, -round(f_val, 8))
        return (-round(f_val, 8), g_step)

    ordered = sorted(scored, key=_sort_key)

    funded: list[tuple[dict[str, Any], float]] = []
    deferred: list[dict[str, Any]] = []
    spent = 0
    for u, f_val in ordered:
        c_eur = int(round(float(u.get("cost_eur") or 0)))
        if budget_eur is None or spent + c_eur <= budget_eur:
            funded.append((u, f_val))
            spent += c_eur
        else:
            deferred.append(u)

    heap: list[tuple[float, int]] = [(0.0, cid) for cid in range(1, crews + 1)]
    heapq.heapify(heap)

    sequence: list[dict[str, Any]] = []
    for step, (u, f_val) in enumerate(funded, start=1):
        avail, cid = heapq.heappop(heap)
        dur = max(0.0, float(u.get("time_days") or 0.0))
        end = avail + dur
        heapq.heappush(heap, (end, cid))
        g_step = int(u.get("greedy_step") or step)
        share_c = float(u.get("share_c") or 0.0)
        sequence.append({
            "step": step,
            "unit": u["id"],
            "name": u["name"],
            "crew": cid,
            "start_day": round(avail, 1),
            "end_day": round(end, 1),
            "cost_eur": int(round(float(u.get("cost_eur") or 0))),
            "time_days": round(dur, 1),
            "share_a": float(u.get("share_a") or 0.0),
            "share_b": float(u.get("share_b") or 0.0),
            "share_c": share_c,
            "hosp_cut": share_c > 0.0,
            "F": round(f_val, 4),
            "rank_delta": g_step - step,
            "sensitivity": u.get("sensitivity"),
        })

    finish_day = round(max((r["end_day"] for r in sequence), default=0.0), 1)
    sequential_days = round(sum(r["time_days"] for r in sequence), 1)
    speedup = round(sequential_days / finish_day, 2) if finish_day > 0.0 else 1.0

    unit_raw_harm = {
        u["id"]: (wb * float(u.get("share_b") or 0.0) + wc * float(u.get("share_c") or 0.0) + wa * float(u.get("share_a") or 0.0))
        for u in units
    }
    total_harm = sum(unit_raw_harm.values())
    if total_harm <= 0.0:
        unit_raw_harm = {u["id"]: 1.0 for u in units}
        total_harm = float(len(units))

    harm_curve: list[dict[str, float]] = [{"day": 0.0, "harm": 1.0}]
    rem_harm = total_harm
    for r in sorted(sequence, key=lambda row: (row["end_day"], row["step"])):
        rem_harm = max(0.0, rem_harm - unit_raw_harm.get(r["unit"], 0.0))
        norm = round(rem_harm / total_harm, 4)
        day = r["end_day"]
        if harm_curve[-1]["day"] == day:
            harm_curve[-1]["harm"] = norm
        else:
            harm_curve.append({"day": day, "harm": norm})

    total_hosp_units = sum(1 for u in units if float(u.get("share_c") or 0.0) > 0.0)
    funded_hosp_rows = [r for r in sequence if r["hosp_cut"]]
    hospitals_fully_restored = len(funded_hosp_rows) == total_hosp_units
    total_hosp_share = sum(float(u.get("share_c") or 0.0) for u in units)
    hospital_share_restored_pct = (
        round(sum(r["share_c"] for r in funded_hosp_rows) / total_hosp_share * 100.0, 1)
        if total_hosp_share > 0.0
        else 100.0
    )
    days_to_restore_all_hospitals = (
        round(max((r["end_day"] for r in funded_hosp_rows), default=0.0), 1)
        if hospitals_fully_restored
        else None
    )

    integ = _integrated_harm(sequence, unit_raw_harm, total_harm)
    if crews == 1:
        single_integ = integ
    else:
        t_seq = 0.0
        single_rows: list[dict[str, Any]] = []
        for r in sequence:
            t_seq += float(r["time_days"])
            single_rows.append({"step": r["step"], "unit": r["unit"], "end_day": t_seq})
        single_integ = _integrated_harm(single_rows, unit_raw_harm, total_harm)

    gain_pct = round((1.0 - integ / single_integ) * 100.0, 1) if single_integ > 0.0 else 0.0
    if gain_pct == 0.0:
        gain_pct = 0.0

    deferred_cost = sum(int(round(float(u.get("cost_eur") or 0))) for u in deferred)
    return {
        "region": data.get("region_key", region),
        "crews": crews,
        "budget_eur": budget_eur,
        "hospitals_first": hospitals_first,
        "weights": {"b": round(wb, 4), "c": round(wc, 4), "a": round(wa, 4)},
        "totals": {
            "total_units": len(units),
            "funded_units": len(sequence),
            "deferred_count": len(deferred),
            "deferred_cost_eur": deferred_cost,
            "total_funded_cost_eur": spent,
            "sequential_days": sequential_days,
            "finish_day": finish_day,
            "speedup_vs_single_crew": speedup,
            "hospitals_fully_restored": hospitals_fully_restored,
            "hospital_share_restored_pct": hospital_share_restored_pct,
            "days_to_restore_all_hospitals": days_to_restore_all_hospitals,
            "integrated_harm_days": round(integ, 2),
            "single_crew_integrated_harm_days": round(single_integ, 2),
            "resilience_gain_pct": gain_pct,
            "residual_unfunded_harm_share": round(harm_curve[-1]["harm"], 4),
        },
        "deferred_units": [u["id"] for u in deferred],
        "sequence": sequence,
        "harm_curve": harm_curve,
    }
