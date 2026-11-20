"""Population-weighted origin-destination (OD) gravity model for C1 detour delay (§4.2).

Computes place-to-place shortest paths on the road graph, weights OD pairs by
    w_ij = pop_i * pop_j * exp(-beta * t0_ij)
and scales affected trips to the supplied daily journeys volume.
Unserved trips (pairs whose shortest path is severed) are quantified separately
from C1 detour person-hours and are never monetized into C1.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from . import assumptions


@dataclass(frozen=True)
class ODModel:
    region: str
    beta: float
    nodes: tuple[int, ...]
    pops: dict[int, float]
    names: dict[int, str]
    base: dict[int, dict[int, float]]


_OD_CACHE: dict[tuple[int, float, int], ODModel] = {}


def build_od(net, *, beta: float = assumptions.OD_GRAVITY_BETA, max_places: int = 50) -> ODModel:
    """Build (and cache per network instance) baseline place-to-place travel times."""
    key = (id(net), round(float(beta), 6), int(max_places))
    cached = _OD_CACHE.get(key)
    if cached is not None:
        return cached

    # Merge places sharing the same snapped graph node (sum population, keep largest place name)
    by_node: dict[int, list[tuple[float, str]]] = {}
    for p in net.data.get("places") or []:
        pop = float(p.get("population") or 0.0)
        if pop <= 0:
            continue
        nd = int(p["node"])
        by_node.setdefault(nd, []).append((pop, str(p.get("name") or nd)))

    ranked = sorted(
        (
            (sum(pop for pop, _ in rows), max(rows, key=lambda r: r[0])[1], nd)
            for nd, rows in by_node.items()
        ),
        key=lambda item: (-item[0], item[2]),
    )[:max_places]

    nodes = tuple(nd for _, _, nd in ranked)
    pops = {nd: pop for pop, _, nd in ranked}
    names = {nd: name for _, name, nd in ranked}
    node_set = set(nodes)

    base: dict[int, dict[int, float]] = {}
    for origin in nodes:
        tmap = net.times([origin], frozenset(), reverse=False)
        base[origin] = {dst: float(tmap[dst]) for dst in node_set if dst != origin and dst in tmap}

    model = ODModel(
        region=str(net.data.get("region") or "unknown"),
        beta=float(beta),
        nodes=nodes,
        pops=pops,
        names=names,
        base=base,
    )
    if len(_OD_CACHE) >= 32:
        _OD_CACHE.clear()
    _OD_CACHE[key] = model
    return model


def _weighted_quantile(pairs: list[tuple[float, float]], q: float) -> float:
    """Weighted quantile q in [0, 1] over list of (value, weight)."""
    if not pairs:
        return 0.0
    ordered = sorted(pairs, key=lambda x: x[0])
    total_w = sum(w for _, w in ordered)
    if total_w <= 0:
        return 0.0
    cutoff = q * total_w
    acc = 0.0
    for val, w in ordered:
        acc += w
        if acc >= cutoff:
            return val
    return ordered[-1][0]


def _score_beta(
    rerouted: list[tuple[int, int, float, float]],
    unserved: list[tuple[int, int, float]],
    pops: dict[int, float],
    beta_val: float,
    journeys: float | None,
    occupancy: float,
    hours: float,
) -> dict[str, Any]:
    rer_w: list[tuple[int, int, float, float]] = []
    uns_w: list[tuple[int, int, float]] = []
    w_rer_sum = 0.0
    w_uns_sum = 0.0

    for i, j, t0, dt in rerouted:
        w = pops[i] * pops[j] * math.exp(-beta_val * t0)
        rer_w.append((i, j, dt, w))
        w_rer_sum += w
    for i, j, t0 in unserved:
        w = pops[i] * pops[j] * math.exp(-beta_val * t0)
        uns_w.append((i, j, w))
        w_uns_sum += w

    w_aff = w_rer_sum + w_uns_sum
    mean_dt = (sum(w * dt for _, _, dt, w in rer_w) / w_rer_sum) if w_rer_sum > 0 else 0.0
    p90_dt = _weighted_quantile([(dt, w) for _, _, dt, w in rer_w], 0.90) if w_rer_sum > 0 else 0.0

    if w_aff <= 0:
        return {
            "c1_ph": 0.0 if journeys is not None else None,
            "rerouted_trips": 0.0 if journeys is not None else None,
            "unserved_trips": 0.0 if journeys is not None else None,
            "mean_detour_min": 0.0,
            "p90_detour_min": 0.0,
            "per_origin_ph": {},
            "per_origin_uns": {},
        }
    if journeys is None:
        return {
            "c1_ph": None,
            "rerouted_trips": None,
            "unserved_trips": None,
            "mean_detour_min": mean_dt,
            "p90_detour_min": p90_dt,
            "per_origin_ph": {},
            "per_origin_uns": {},
        }

    scale = float(journeys) / w_aff
    day_factor = float(hours) / 24.0
    c1_ph = 0.0
    per_origin_ph: dict[int, float] = {}
    for i, _j, dt, w in rer_w:
        ph = scale * w * occupancy * (dt / 60.0) * day_factor
        c1_ph += ph
        per_origin_ph[i] = per_origin_ph.get(i, 0.0) + ph

    per_origin_uns: dict[int, float] = {}
    for i, _j, w in uns_w:
        trips = scale * w
        per_origin_uns[i] = per_origin_uns.get(i, 0.0) + trips

    return {
        "c1_ph": c1_ph,
        "rerouted_trips": scale * w_rer_sum,
        "unserved_trips": scale * w_uns_sum,
        "mean_detour_min": mean_dt,
        "p90_detour_min": p90_dt,
        "per_origin_ph": per_origin_ph,
        "per_origin_uns": per_origin_uns,
    }


def evaluate_od(
    od: ODModel,
    net,
    closed: frozenset[int],
    *,
    journeys: float | None,
    occupancy: float,
    hours: float,
) -> dict[str, Any]:
    """Evaluate place-to-place OD detour delay and unserved trips for a closed edge set."""
    if not closed or len(od.nodes) < 2:
        return {
            "c1_person_hours": 0 if journeys is not None else None,
            "rerouted_trips_per_day": 0.0 if journeys is not None else None,
            "unserved_trips_per_day": 0.0 if journeys is not None else None,
            "unserved_person_hours_equiv": 0 if journeys is not None else None,
            "mean_detour_min": 0.0,
            "p90_detour_min": 0.0,
            "affected_pairs": 0,
            "unserved_pairs": 0,
            "top_places_losing": [],
            "beta": od.beta,
            "beta_band": {b: (0 if journeys is not None else None) for b in assumptions.OD_GRAVITY_BETA_BAND},
            "method": "od_gravity",
            "provenance": "Modelled (gravity, beta assumed)",
        }

    rerouted: list[tuple[int, int, float, float]] = []
    unserved: list[tuple[int, int, float]] = []
    for origin in od.nodes:
        base_map = od.base.get(origin)
        if not base_map:
            continue
        after_map = net.times([origin], closed, reverse=False)
        for dst, t0 in base_map.items():
            t1 = after_map.get(dst)
            if t1 is None:
                unserved.append((origin, dst, t0))
            elif t1 > t0 + 1e-6:
                rerouted.append((origin, dst, t0, float(t1) - t0))

    main = _score_beta(rerouted, unserved, od.pops, od.beta, journeys, occupancy, hours)
    beta_band: dict[float, int | None] = {}
    for b_val in assumptions.OD_GRAVITY_BETA_BAND:
        b_res = _score_beta(rerouted, unserved, od.pops, b_val, journeys, occupancy, hours)
        beta_band[b_val] = round(b_res["c1_ph"]) if b_res["c1_ph"] is not None else None

    all_origins = set(main["per_origin_ph"].keys()) | set(main["per_origin_uns"].keys())
    top_places = sorted(
        (
            {
                "place": od.names[nd],
                "unserved_trips": round(main["per_origin_uns"].get(nd, 0.0), 1),
                "extra_person_hours": round(main["per_origin_ph"].get(nd, 0.0), 1),
            }
            for nd in all_origins
        ),
        key=lambda r: (-r["unserved_trips"], -r["extra_person_hours"], r["place"]),
    )[:5]

    uns_trips = main["unserved_trips"]
    uns_equiv = (
        round(uns_trips * occupancy * (assumptions.OD_UNSERVED_PENALTY_MIN / 60.0) * (hours / 24.0))
        if uns_trips is not None
        else None
    )

    return {
        "c1_person_hours": round(main["c1_ph"]) if main["c1_ph"] is not None else None,
        "rerouted_trips_per_day": round(main["rerouted_trips"], 1) if main["rerouted_trips"] is not None else None,
        "unserved_trips_per_day": round(uns_trips, 1) if uns_trips is not None else None,
        "unserved_person_hours_equiv": uns_equiv,
        "mean_detour_min": round(main["mean_detour_min"], 1),
        "p90_detour_min": round(main["p90_detour_min"], 1),
        "affected_pairs": len(rerouted) + len(unserved),
        "unserved_pairs": len(unserved),
        "top_places_losing": top_places,
        "beta": od.beta,
        "beta_band": beta_band,
        "method": "od_gravity",
        "provenance": "Modelled (gravity, beta assumed)",
    }
