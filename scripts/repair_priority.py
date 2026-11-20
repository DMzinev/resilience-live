"""Hybrid-F repair prioritisation: which damaged road sections to repair first, and in what order.

    F(u | state) = [ w1*B + w2*C + w3*A ] / effort(u)

    A  structural importance: length-weighted NACH of the section (scripts/nach.py), as a share of the total
    B  link criticality: reduction of the generalised travel cost (time * value of time + km * cost per km)
       between the largest settlements when the section is reopened (marginal, given what is already reopened)
    C  loss of access: people who regain access to life-critical / essential / community services within the
       tier thresholds of app/assumptions.py (tier weights 1.0 / 0.5 / 0.2), marginal like B
    effort = 0.5 * cost / mean cost + 0.5 * time / mean time   (repair cost and repair time)

B, C and A are *shares* of their totals over all damaged sections, so the three criteria are comparable and
the weights w1..w3 mean what they say (defaults 0.4 / 0.4 / 0.2, adjustable, with sensitivity analysis).

Ordering = greedy by F (marginal, recomputed after every repair). For the best M sections an exhaustive
dynamic-programming search over all orders is run as well, to report how far greedy is from the optimum
(objective: harm integrated over time, one crew). Sensitivity: 500 random draws of the weights and of the
cost/time factors give the rank range of every section (P10/P50/P90) and its probability of being in the top 10.

Every repair cost, repair time and valuation parameter is an ASSUMPTION (see ASSUMPTIONS, exported into the
output). They are placeholders to be replaced with municipal / road-agency unit costs.

Usage:
    python scripts/nach.py data/gabrovo.json
    python scripts/build_gabrovo_flood.py ../.cache/jrc/floodmap_EFAS_RP100_C.tif
    python scripts/repair_priority.py                       # writes data/gabrovo_priority.json
    python scripts/repair_priority.py --w-b 0.5 --w-c 0.3 --w-a 0.2 --crews 2
"""
from __future__ import annotations

import argparse
import heapq
import itertools
import json
import math
import os
import sys
import time
from datetime import datetime, timezone
from multiprocessing import get_all_start_methods, get_context
from pathlib import Path
from typing import Any

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from shapely.geometry import LineString, shape
from shapely.affinity import scale as shapely_scale
from shapely.ops import unary_union
from shapely.prepared import prep

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import assumptions, network  # noqa: E402
from app.hazard_adapters import flood as flood_adapter  # noqa: E402

# ---------------------------------------------------------------------------
# Assumptions (all of them are team assumptions, not observations)
# ---------------------------------------------------------------------------
ASSUMPTIONS: dict[str, Any] = {
    "weights_default": {"B_link_criticality": 0.4, "C_access_loss": 0.4, "A_nach": 0.2},
    "effort_mix": {"cost": 0.5, "time": 0.5},
    "value_of_time_eur_per_h": 9.0,
    "vehicle_cost_eur_per_km": 0.30,
    "unreachable_penalty_min": 480.0,        # a pair with no road connection is charged 8 h ...
    "unreachable_penalty_km": 100.0,         # ... and 100 km (stand-in for walking / air / boat; reported separately)
    "od_places": 50,                         # largest populated places form the origin-destination set
    "od_demand": "population_i * population_j (gravity without distance decay)",
    "repair_cost_eur_per_m": {"primary": 350, "secondary": 280, "tertiary": 200, "unclassified": 140,
                              "residential": 110, "living_street": 90, "default": 150},
    "cleanup_eur_per_m": 40,                 # debris and mud removal on every flooded metre
    "bridge_eur_per_m": 4000,
    "bridge_fixed_eur": 15000,               # inspection and temporary works
    "damage_fraction_by_depth_class": {"shallow": 0.05, "moderate": 0.20, "deep": 0.50, "unknown": 0.20},
    "mobilisation_days": {"road": 1.0, "bridge": 7.0},
    "productivity_m_per_day": {"road": 200.0, "bridge": 10.0},
    "time_damage_multiplier": 3.0,           # time = mobilisation + length / productivity * (1 + 3 * damage)
    "max_unit_length_m": 100000.0,           # a connected damaged road is one repair section (partial repair does not reopen it)
    "min_flooded_m": 25.0,                   # a closed section is charged for at least this many flooded metres
    "crews": 1,
    "flood_buffer_m": 25.0,
    "exact_top_m": 8,
    "sensitivity_draws": 500,
    "sensitivity_seed": 42,
    "cost_time_factor_bounds": [0.7, 1.3],
    "provenance": "team_assumption_unverified: replace by municipal / road-agency unit costs before any real use",
}
LABEL = {"A": "Modelled (OSM street structure)", "B": "Modelled (assumed value of time and vehicle cost)",
         "C": "Modelled (tier thresholds are team assumptions)", "cost_time": "Assumed"}


# ---------------------------------------------------------------------------
# Repair units: connected, same-road groups of closed edges (a corridor reopens only when all of it is repaired)
# ---------------------------------------------------------------------------
GENERIC_ROAD = {"motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street",
                "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link", "road", "service"}


def build_units(data: dict[str, Any], closed: set[int], crossings: dict[str, dict]) -> list[dict[str, Any]]:
    edges = data["edges"]
    by_way: dict[Any, list[int]] = {}
    for i in sorted(closed):
        road = edges[i].get("road")
        key = ("road", road) if road and road not in GENERIC_ROAD else ("way", edges[i].get("way", f"e{i}"))
        by_way.setdefault(key, []).append(i)
    cap = ASSUMPTIONS["max_unit_length_m"] / 1000.0
    units: list[list[int]] = []
    for group in by_way.values():
        node_edges: dict[int, list[int]] = {}
        for i in group:
            for n in (edges[i]["a"], edges[i]["b"]):
                node_edges.setdefault(n, []).append(i)
        seen: set[int] = set()
        for start in group:
            if start in seen:
                continue
            component, stack = [], [start]
            seen.add(start)
            while stack:
                cur = stack.pop()
                component.append(cur)
                for n in (edges[cur]["a"], edges[cur]["b"]):
                    for nxt in node_edges[n]:
                        if nxt not in seen:
                            seen.add(nxt)
                            stack.append(nxt)
            # walk the component from a loose end so that pieces stay contiguous
            degree = {}
            for i in component:
                for n in (edges[i]["a"], edges[i]["b"]):
                    degree[n] = degree.get(n, 0) + 1
            ends = [n for n, d in degree.items() if d == 1]
            order, visited = [], set()
            frontier = [ends[0] if ends else edges[component[0]]["a"]]
            while len(visited) < len(component):
                if not frontier:   # branched or cyclic remainder
                    frontier = [edges[next(i for i in component if i not in visited)]["a"]]
                node = frontier.pop()
                for i in node_edges.get(node, []):
                    if i not in visited:
                        visited.add(i)
                        order.append(i)
                        frontier.append(edges[i]["b"] if edges[i]["a"] == node else edges[i]["a"])
            piece, length = [], 0.0
            for i in order:
                piece.append(i)
                length += edges[i]["km"]
                if length >= cap:
                    units.append(piece)
                    piece, length = [], 0.0
            if piece:
                units.append(piece)

    crossing_of_edge = {e: cid for cid, c in crossings.items() for e in c.get("edges", [])}
    places = data["places"]
    result = []
    for k, piece in enumerate(units, 1):
        lats = [data["nodes"][edges[i]["a"]][0] for i in piece]
        lons = [data["nodes"][edges[i]["a"]][1] for i in piece]
        lat, lon = sum(lats) / len(lats), sum(lons) / len(lons)
        near = min(places, key=lambda p: (p["lat"] - lat) ** 2 + ((p["lon"] - lon) * 0.74) ** 2)["name"] if places else "area"
        main = max(piece, key=lambda i: edges[i]["km"])
        road = str(edges[main].get("road") or edges[main].get("highway") or "road")
        bridge_ids = sorted({crossing_of_edge[i] for i in piece if i in crossing_of_edge})
        is_bridge = any(edges[i].get("bridge") for i in piece)
        result.append({
            "id": f"R{k:03d}", "edges": piece, "road": road, "highway": edges[main].get("highway"),
            "name": f"{road.replace('_', ' ')} near {near}" + (" (bridge)" if is_bridge and len(piece) == 1 else ""),
            "bridge": is_bridge, "crossings": bridge_ids,
            "length_m": round(sum(edges[i]["km"] for i in piece) * 1000.0),
            "lat": round(lat, 5), "lon": round(lon, 5),
        })
    return result


def depth_profile(data: dict[str, Any], units: list[dict[str, Any]], geojson: dict[str, Any]) -> None:
    """Fill unit['flooded_m'] (metres of road per depth class, within the buffered flood polygons).

    Only the flooded part of a closed section is repaired / cleaned; the rest of the road is merely closed by the
    footprint rule (buffer). Works in a local metric projection (equirectangular around the region centre)."""
    lat0 = sum(n[0] for n in data["nodes"]) / len(data["nodes"])
    kx, ky = 111320.0 * math.cos(math.radians(lat0)), 110540.0
    buffer_m = ASSUMPTIONS["flood_buffer_m"]
    bands: dict[str, list] = {}
    for feat in geojson["features"]:
        geom = shapely_scale(shape(feat["geometry"]), xfact=kx, yfact=ky, origin=(0, 0))
        bands.setdefault(feat["properties"].get("depth_class", "unknown"), []).append(geom)
    raw = {name: unary_union(geoms).buffer(buffer_m) for name, geoms in bands.items()}
    prepared = {name: prep(g) for name, g in raw.items()}
    order = [n for n in ("deep", "moderate", "shallow", "unknown") if n in raw]          # worst class wins
    floor = ASSUMPTIONS["min_flooded_m"]
    for u in units:
        metres: dict[str, float] = {}                         # flooded metres per depth class, road part
        bridge_metres: dict[str, float] = {}                  # same, bridge part
        bridge_len, bridge_ways = 0.0, set()
        for i in u["edges"]:
            edge = data["edges"][i]
            shp = edge.get("shape")
            if not shp or len(shp) < 2:
                continue
            target = bridge_metres if edge.get("bridge") else metres
            if edge.get("bridge"):
                bridge_len += edge["km"] * 1000.0
                bridge_ways.add(edge.get("way", i))
            left = LineString([(p[1] * kx, p[0] * ky) for p in shp])
            for name in order:
                if left.is_empty:
                    break
                if prepared[name].intersects(left):
                    hit = left.intersection(raw[name])
                    target[name] = target.get(name, 0.0) + hit.length
                    left = left.difference(raw[name])
        if bridge_len and not bridge_metres:
            bridge_metres["shallow"] = bridge_len
        total = sum(metres.values()) + sum(bridge_metres.values())
        if total < floor:                                    # closed by the buffer rule only: charge a minimum
            metres["shallow"] = metres.get("shallow", 0.0) + (floor - total)
            total = floor
        u["flooded_m"] = {k: round(v, 1) for k, v in metres.items() if v > 0}
        u["bridge_flooded_m"] = {k: round(v, 1) for k, v in bridge_metres.items() if v > 0}
        u["bridge_length_m"] = round(bridge_len)
        u["bridge_count"] = len(bridge_ways)
        u["flooded_total_m"] = round(total)
        allm: dict[str, float] = dict(metres)
        for k, v in bridge_metres.items():
            allm[k] = allm.get(k, 0.0) + v
        u["depth_share"] = {k: round(v / total, 3) for k, v in allm.items() if v / total > 0}


def cost_and_time(u: dict[str, Any]) -> None:
    a = ASSUMPTIONS
    frac = a["damage_fraction_by_depth_class"]
    mult = a["time_damage_multiplier"]

    def damage_of(metres: dict[str, float]) -> float:
        total = sum(metres.values())
        return sum(frac.get(k, frac["unknown"]) * v for k, v in metres.items()) / total if total else 0.0

    hw = (u.get("highway") or "").replace("_link", "")
    rate = a["repair_cost_eur_per_m"].get(hw, a["repair_cost_eur_per_m"]["default"])
    # road part: only the flooded metres are cleaned and repaired
    cost = sum(v * (a["cleanup_eur_per_m"] + rate * frac.get(k, frac["unknown"])) for k, v in u["flooded_m"].items())
    days = sum(v / a["productivity_m_per_day"]["road"] * (1 + mult * frac.get(k, frac["unknown"])) for k, v in u["flooded_m"].items())
    mobilisation = a["mobilisation_days"]["road"]
    # bridge part: a bridge is inspected / repaired as a whole, not by flooded metre
    if u["bridge_length_m"]:
        d_b = damage_of(u["bridge_flooded_m"])
        cost += u["bridge_count"] * a["bridge_fixed_eur"] + u["bridge_length_m"] * a["bridge_eur_per_m"] * d_b
        days += u["bridge_length_m"] / a["productivity_m_per_day"]["bridge"] * (1 + mult * d_b)
        mobilisation = a["mobilisation_days"]["bridge"]
    days += mobilisation
    damage = damage_of({**u["flooded_m"], **{k: u["flooded_m"].get(k, 0.0) + v for k, v in u["bridge_flooded_m"].items()}})
    u["damage_fraction"] = round(damage, 3)
    u["cost_eur"] = round(cost)
    u["time_days"] = round(days, 1)


# ---------------------------------------------------------------------------
# Network evaluator (B and C), scipy shortest paths
# ---------------------------------------------------------------------------
class Evaluator:
    def __init__(self, data: dict[str, Any], units: list[dict[str, Any]]):
        a = ASSUMPTIONS
        self.n = len(data["nodes"])
        edges = data["edges"]
        us, vs, es, ts, gs = [], [], [], [], []
        for i, e in enumerate(edges):
            if e["a"] == e["b"]:
                continue
            minutes = max(float(e["min"]), 1e-6)
            gtc = minutes / 60.0 * a["value_of_time_eur_per_h"] + float(e["km"]) * a["vehicle_cost_eur_per_km"]
            for (x, y) in ((e["a"], e["b"]),) + (() if e["oneway"] else ((e["b"], e["a"]),)):
                us.append(x), vs.append(y), es.append(i), ts.append(minutes), gs.append(gtc)
        key = np.array(us, dtype=np.int64) * self.n + np.array(vs, dtype=np.int64)
        order = np.lexsort((np.array(ts), key))                       # by (u, v), cheapest parallel arc first
        self.u = np.array(us)[order]
        self.v = np.array(vs)[order]
        self.e = np.array(es)[order]
        self.t = np.array(ts)[order]
        self.g = np.array(gs)[order]
        self.key = key[order]
        self.n_edges = len(edges)

        places = [p for p in data["places"] if p.get("population")]
        places.sort(key=lambda p: -p["population"])
        self.place_nodes = np.array([p["node"] for p in places])
        self.place_pops = np.array([p["population"] for p in places], dtype=float)
        top = places[: a["od_places"]]
        self.od_nodes = np.array([p["node"] for p in top])
        pops = np.array([p["population"] for p in top], dtype=float)
        self.od_weight = np.outer(pops, pops)
        np.fill_diagonal(self.od_weight, 0.0)

        tiers: dict[str, set[int]] = {t: set() for t in assumptions.SERVICE_TIERS}
        for s in data["services"]:
            tiers[s["tier"]].add(s["node"])
        tiers["life_critical"].update(h["node"] for h in data["hospitals"])
        self.tiers = {t: np.array(sorted(nodes)) for t, nodes in tiers.items() if nodes}
        self.unit_edges = {u["id"]: np.array(u["edges"]) for u in units}
        self.penalty = a["unreachable_penalty_min"] / 60.0 * a["value_of_time_eur_per_h"] + a["unreachable_penalty_km"] * a["vehicle_cost_eur_per_km"]
        self.cache: dict[frozenset, dict[str, Any]] = {}

    def _matrices(self, closed_edges: np.ndarray):
        mask = np.ones(self.n_edges, dtype=bool)
        if closed_edges.size:
            mask[closed_edges] = False
        alive = np.nonzero(mask[self.e])[0]
        first = np.unique(self.key[alive], return_index=True)[1]
        idx = alive[first]
        shape_ = (self.n, self.n)
        return (csr_matrix((self.t[idx], (self.u[idx], self.v[idx])), shape=shape_),
                csr_matrix((self.g[idx], (self.u[idx], self.v[idx])), shape=shape_))

    def evaluate(self, closed_units: frozenset) -> dict[str, Any]:
        if closed_units in self.cache:
            return self.cache[closed_units]
        closed = np.concatenate([self.unit_edges[u] for u in closed_units]) if closed_units else np.array([], dtype=int)
        tmat, gmat = self._matrices(closed)
        dist = dijkstra(gmat, directed=True, indices=self.od_nodes)[:, self.od_nodes]
        unreachable = ~np.isfinite(dist)
        np.fill_diagonal(unreachable, False)
        gtc_total = float((np.where(unreachable, self.penalty, np.where(np.isfinite(dist), dist, 0.0)) * self.od_weight).sum())
        access, reverse = {}, tmat.T.tocsr()
        for tier, nodes in self.tiers.items():
            d = dijkstra(reverse, directed=True, indices=nodes, min_only=True)
            ok = d[self.place_nodes] <= assumptions.SERVICE_TIERS[tier]["threshold_min"]
            access[tier] = float(self.place_pops[ok].sum())
        out = {"gtc": gtc_total, "access": access, "disconnected_pairs": int(unreachable.sum())}
        self.cache[closed_units] = out
        return out


class Objective:
    """Harm H(closed set) = w1*b + w2*c + w3*a with b, c normalised by their all-closed values."""

    def __init__(self, ev: Evaluator, units: list[dict[str, Any]], nach_share: dict[str, float], weights: tuple[float, float, float]):
        self.ev, self.nach_share, self.w = ev, nach_share, weights
        self.all = frozenset(u["id"] for u in units)
        self.none = ev.evaluate(frozenset())
        full = ev.evaluate(self.all)
        self.d_b = full["gtc"] - self.none["gtc"]
        self.tier_w = {t: assumptions.SERVICE_TIERS[t]["weight"] for t in ev.tiers}
        self.d_c = sum(self.tier_w[t] * (self.none["access"][t] - full["access"][t]) for t in ev.tiers)

    def parts(self, closed: frozenset) -> tuple[float, float, float]:
        r = self.ev.evaluate(closed)
        b = (r["gtc"] - self.none["gtc"]) / self.d_b if self.d_b > 1e-9 else 0.0
        c = sum(self.tier_w[t] * (self.none["access"][t] - r["access"][t]) for t in self.ev.tiers) / self.d_c if self.d_c > 1e-9 else 0.0
        a = sum(self.nach_share[u] for u in closed)
        return b, c, a

    def harm(self, closed: frozenset) -> float:
        b, c, a = self.parts(closed)
        return self.w[0] * b + self.w[1] * c + self.w[2] * a


def effort(u: dict[str, Any], mean_cost: float, mean_time: float, cost_f: float = 1.0, time_f: float = 1.0) -> float:
    mix = ASSUMPTIONS["effort_mix"]
    return mix["cost"] * u["cost_eur"] * cost_f / mean_cost + mix["time"] * u["time_days"] * time_f / mean_time


# ---------------------------------------------------------------------------
# Ordering
# ---------------------------------------------------------------------------
_OBJ: Objective | None = None


def _harm_without(task: tuple[frozenset, str]) -> tuple[str, float]:
    state, k = task
    assert _OBJ is not None
    return k, _OBJ.harm(state - {k})


def greedy(obj: Objective, units: dict[str, dict[str, Any]], mean_cost: float, mean_time: float,
           workers: int = 0) -> list[dict[str, Any]]:
    """Greedy by marginal F, recomputed for every candidate after each repair.

    No lazy evaluation: the gains are not submodular (a road corridor gives nothing until it is reopened as a whole,
    and two parallel detours substitute for each other), so a stale upper bound would be wrong. The candidates of one
    step are evaluated in parallel."""
    global _OBJ
    _OBJ = obj
    state = frozenset(obj.all)
    eff = {k: effort(u, mean_cost, mean_time) for k, u in units.items()}
    seq: list[dict[str, Any]] = []
    workers = workers or min(os.cpu_count() or 1, 16)
    pool = get_context("fork").Pool(workers) if (workers > 1 and "fork" in get_all_start_methods()) else None      # fork: workers inherit _OBJ
    try:
        while state:
            h_cur = obj.harm(state)
            tasks = [(state, k) for k in sorted(state)]
            results = pool.map(_harm_without, tasks, chunksize=max(1, len(tasks) // (workers * 4))) if pool else [_harm_without(t) for t in tasks]
            best = max(results, key=lambda r: ((h_cur - r[1]) / eff[r[0]], r[0]))
            k = best[0]
            f = (h_cur - best[1]) / eff[k]
            before, after = obj.parts(state), obj.parts(state - {k})
            seq.append({"unit": k, "F": f, "gain_b": obj.w[0] * (before[0] - after[0]), "gain_c": obj.w[1] * (before[1] - after[1]),
                        "gain_a": obj.w[2] * (before[2] - after[2])})
            state = state - {k}
    finally:
        if pool:
            pool.close()
            pool.join()
    return seq


def schedule(order: list[str], units: dict[str, dict[str, Any]], crews: int) -> dict[str, tuple[float, float]]:
    free = [0.0] * max(1, crews)
    out = {}
    for k in order:
        i = min(range(len(free)), key=lambda j: free[j])
        start = free[i]
        free[i] = start + units[k]["time_days"]
        out[k] = (start, free[i])
    return out


def exact_order(obj: Objective, units: dict[str, dict[str, Any]], top: list[str], greedy_order: list[str]) -> dict[str, Any]:
    """Optimal order of `top` units (others stay closed) minimising sum(harm * duration), one crew; plus greedy's value."""
    m = len(top)
    base = frozenset(obj.all - set(top))
    dur = [units[k]["time_days"] for k in top]
    harm_cache: dict[int, float] = {}

    def h(mask: int) -> float:                               # mask = units of `top` already repaired
        if mask not in harm_cache:
            harm_cache[mask] = obj.harm(base | frozenset(top[i] for i in range(m) if not mask >> i & 1))
        return harm_cache[mask]

    best = {0: (0.0, [])}
    for mask in range(1 << m):
        if mask not in best:
            continue
        cost_so_far, path = best[mask]
        for i in range(m):
            if mask >> i & 1:
                continue
            nxt = mask | 1 << i
            val = cost_so_far + h(mask) * dur[i]
            if nxt not in best or val < best[nxt][0] - 1e-12:
                best[nxt] = (val, path + [i])
    opt_val, opt_path = best[(1 << m) - 1]
    g_order = [top.index(k) for k in greedy_order if k in top]
    mask, g_val = 0, 0.0
    for i in g_order:
        g_val += h(mask) * dur[i]
        mask |= 1 << i
    return {"units": top, "optimal_order": [top[i] for i in opt_path], "greedy_order": [top[i] for i in g_order],
            "optimal_objective": round(opt_val, 4), "greedy_objective": round(g_val, 4),
            "greedy_gap_pct": round((g_val / opt_val - 1.0) * 100, 2) if opt_val > 0 else 0.0,
            "objective": "harm * days integrated over the repair sequence (one crew); lower is better"}


def sensitivity(units: list[dict[str, Any]], standalone: dict[str, tuple[float, float, float]], weights) -> dict[str, dict[str, Any]]:
    a = ASSUMPTIONS
    rng = np.random.default_rng(a["sensitivity_seed"])
    ids = [u["id"] for u in units]
    b = np.array([standalone[k][0] for k in ids])
    c = np.array([standalone[k][1] for k in ids])
    an = np.array([standalone[k][2] for k in ids])
    cost = np.array([u["cost_eur"] for u in units], dtype=float)
    days = np.array([u["time_days"] for u in units], dtype=float)
    lo, hi = a["cost_time_factor_bounds"]
    ranks = []
    for _ in range(a["sensitivity_draws"]):
        w = rng.dirichlet(np.array(weights) * 20.0 + 1e-3)
        cf = rng.uniform(lo, hi, len(ids))
        tf = rng.uniform(lo, hi, len(ids))
        ben = w[0] * b + w[1] * c + w[2] * an
        eff = a["effort_mix"]["cost"] * cost * cf / (cost * cf).mean() + a["effort_mix"]["time"] * days * tf / (days * tf).mean()
        score = ben / eff
        ranks.append((-score).argsort().argsort() + 1)
    ranks = np.array(ranks)
    return {k: {"rank_p10": int(np.percentile(ranks[:, i], 10)), "rank_p50": int(np.percentile(ranks[:, i], 50)),
                "rank_p90": int(np.percentile(ranks[:, i], 90)), "prob_top10": round(float((ranks[:, i] <= 10).mean()), 3)}
            for i, k in enumerate(ids)}


# ---------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--region", default="gabrovo")
    parser.add_argument("--nach", type=Path, help="NACH JSON (default data/<region>_nach.json)")
    parser.add_argument("--hazard", type=Path, default=ROOT / "data" / "replay" / "gabrovo_flood_rp100.json")
    parser.add_argument("--out", type=Path, help="default data/<region>_priority.json")
    parser.add_argument("--w-b", type=float, default=ASSUMPTIONS["weights_default"]["B_link_criticality"])
    parser.add_argument("--w-c", type=float, default=ASSUMPTIONS["weights_default"]["C_access_loss"])
    parser.add_argument("--w-a", type=float, default=ASSUMPTIONS["weights_default"]["A_nach"])
    parser.add_argument("--crews", type=int, default=ASSUMPTIONS["crews"])
    parser.add_argument("--exact-top", type=int, default=ASSUMPTIONS["exact_top_m"])
    args = parser.parse_args()
    t0 = time.monotonic()

    total_w = args.w_b + args.w_c + args.w_a
    weights = (args.w_b / total_w, args.w_c / total_w, args.w_a / total_w)
    net = network.load_region(args.region)
    data = net.data
    hazard = json.loads(args.hazard.read_text(encoding="utf-8"))
    nach = json.loads((args.nach or ROOT / "data" / f"{args.region}_nach.json").read_text(encoding="utf-8"))
    nach_values = nach["edges"]["nach"]
    nach_max = max(nach_values) or 1.0

    fp = flood_adapter.from_geojson(net, hazard["geometry"], buffer_m=ASSUMPTIONS["flood_buffer_m"],
                                    event_id=hazard["event_id"], duration_hours=hazard.get("duration_hours"),
                                    duration_source=hazard.get("duration_source", "assumed"), confidence="modelled")
    closed = {r.edge_index for r in fp.closed_edges}
    if not closed:
        raise SystemExit("The hazard footprint closes no road edge: nothing to prioritise.")
    units = build_units(data, closed, net.crossings)
    depth_profile(data, units, hazard["geometry"])
    for u in units:
        cost_and_time(u)
        length = sum(data["edges"][i]["km"] for i in u["edges"]) or 1e-9
        u["nach_mean"] = round(sum(nach_values[i] * data["edges"][i]["km"] for i in u["edges"]) / length / nach_max, 3)
    mass = {u["id"]: u["nach_mean"] * u["length_m"] for u in units}
    mass_total = sum(mass.values()) or 1.0
    nach_share = {k: v / mass_total for k, v in mass.items()}
    by_id = {u["id"]: u for u in units}
    print(f"{len(closed)} closed edges -> {len(units)} repair sections "
          f"({sum(u['length_m'] for u in units) / 1000:.1f} km, {sum(1 for u in units if u['bridge'])} with bridges)")

    ev = Evaluator(data, units)
    obj = Objective(ev, units, nach_share, weights)
    mean_cost = sum(u["cost_eur"] for u in units) / len(units)
    mean_time = sum(u["time_days"] for u in units) / len(units)

    full = obj.all
    standalone = {}
    for u in units:
        after = full - {u["id"]}
        pb, pc = obj.parts(full), obj.parts(after)
        standalone[u["id"]] = (pb[0] - pc[0], pb[1] - pc[1], nach_share[u["id"]])
    sens = sensitivity(units, standalone, weights)
    print(f"standalone gains done in {time.monotonic() - t0:.0f} s; evaluations cached: {len(ev.cache)}")

    seq = greedy(obj, by_id, mean_cost, mean_time)
    order = [s["unit"] for s in seq]
    sched = schedule(order, by_id, args.crews)
    print(f"greedy done in {time.monotonic() - t0:.0f} s; evaluations: {len(ev.cache)}")

    # timeline: harm after each completion (completion order may differ from the greedy order with several crews)
    finish = sorted(order, key=lambda k: sched[k][1])
    done: set[str] = set()
    curve = [{"day": 0.0, "harm": 1.0, "repaired": 0, "people_without_life_critical_access": None}]
    base_lc = obj.none["access"]["life_critical"]
    for k in finish:
        done.add(k)
        state = full - done
        r = ev.evaluate(state)
        curve.append({"day": round(sched[k][1], 1), "harm": round(obj.harm(state) / max(1e-9, obj.harm(full)), 4),
                      "repaired": len(done), "people_without_life_critical_access": round(base_lc - r["access"]["life_critical"])})
    curve[0]["people_without_life_critical_access"] = round(base_lc - ev.evaluate(full)["access"]["life_critical"])

    top_ids = sorted(standalone, key=lambda k: -(weights[0] * standalone[k][0] + weights[1] * standalone[k][1] + weights[2] * standalone[k][2]) / effort(by_id[k], mean_cost, mean_time))[: args.exact_top]
    exact = exact_order(obj, by_id, top_ids, order) if args.exact_top >= 2 else None

    cum_cost = 0.0
    rows = []
    for step, s in enumerate(seq, 1):
        u = by_id[s["unit"]]
        cum_cost += u["cost_eur"]
        rows.append({"step": step, "unit": u["id"], "name": u["name"], "F": round(s["F"], 4),
                     "gain_b": round(s["gain_b"], 4), "gain_c": round(s["gain_c"], 4), "gain_a": round(s["gain_a"], 4),
                     "start_day": round(sched[u["id"]][0], 1), "end_day": round(sched[u["id"]][1], 1),
                     "cost_eur": u["cost_eur"], "cumulative_cost_eur": round(cum_cost)})
    step_of = {r["unit"]: r["step"] for r in rows}
    unit_rows = []
    for u in units:
        k = u["id"]
        sb, sc, sa = standalone[k]
        unit_rows.append({
            "id": k, "name": u["name"], "road": u["road"], "highway": u["highway"], "bridge": u["bridge"], "crossings": u["crossings"],
            "lat": u["lat"], "lon": u["lon"], "length_m": u["length_m"], "edges": u["edges"],
            "shape": [data["edges"][i]["shape"] for i in u["edges"]],
            "flooded_m": u["flooded_total_m"], "nach_mean": u["nach_mean"], "depth_share": u["depth_share"], "damage_fraction": u["damage_fraction"],
            "cost_eur": u["cost_eur"], "time_days": u["time_days"],
            "share_a": round(sa, 4), "share_b": round(sb, 4), "share_c": round(sc, 4),
            "standalone_F": round((weights[0] * sb + weights[1] * sc + weights[2] * sa) / effort(u, mean_cost, mean_time), 4),
            "greedy_step": step_of[k], "sensitivity": sens[k],
        })
    unit_rows.sort(key=lambda r: r["greedy_step"])

    segs = sorted((i for i, ok in enumerate(nach["edges"]["nach"]) if ok), key=lambda i: -nach_values[i])[:60]
    payload = {
        "schema": "resilience-priority-v1",
        "region": data["region"], "region_key": args.region,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "formula": "F = (w1*B + w2*C + w3*A) / effort;  effort = 0.5*cost/mean + 0.5*time/mean;  greedy on marginal F",
        "weights": {"B_link_criticality": round(weights[0], 3), "C_access_loss": round(weights[1], 3), "A_nach": round(weights[2], 3)},
        "labels": LABEL,
        "hazard": {k: hazard.get(k) for k in ("event_id", "name", "source", "ref", "label", "return_period_years", "confidence", "glofas_context")}
                  | {"buffer_m": ASSUMPTIONS["flood_buffer_m"], "geometry": hazard["geometry"]},
        "totals": {"closed_edges": len(closed), "repair_sections": len(units), "closed_km": round(sum(u["length_m"] for u in units) / 1000, 1),
                   "cost_eur": sum(u["cost_eur"] for u in units), "sequential_days": round(sum(u["time_days"] for u in units), 1),
                   "finish_day": round(max(e for _, e in sched.values()), 1), "crews": args.crews,
                   "people_without_life_critical_access_at_start": curve[0]["people_without_life_critical_access"],
                   "od_places": len(ev.od_nodes), "disconnected_od_pairs_at_start": ev.evaluate(full)["disconnected_pairs"]},
        "sequence": rows, "units": unit_rows, "curve": curve, "exact_check": exact,
        "nach_top_segments": [{"edge": i, "nach": round(nach_values[i], 3), "road": str(data["edges"][i].get("road")),
                               "shape": data["edges"][i]["shape"]} for i in segs],
        "assumptions": ASSUMPTIONS,
        "limitations": [
            "The flood is a MODELLED 1-in-100-year scenario (Copernicus EMS / JRC hazard map, 100 m); there is no observed flood extent for this area.",
            "Repair costs, repair times, value of time and all weights are team assumptions, not data.",
            "Only residential and higher road classes are modelled; service roads and tracks may offer unmodelled alternatives.",
            "Population is OSM / Wikidata (unverified against NSI 2021); places without a value count as 0.",
            "B uses a gravity-free demand proxy between the 50 largest places, not measured traffic.",
            "Greedy ordering is a heuristic; exact_check reports the gap to the optimum for the top sections only.",
            "NACH describes street-network structure, not traffic or damage.",
        ],
        "seconds": round(time.monotonic() - t0, 1),
    }
    out = args.out or ROOT / "data" / f"{args.region}_priority.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote {out} ({out.stat().st_size / 1e6:.2f} MB) in {payload['seconds']} s")
    for r in rows[:10]:
        print(f"  {r['step']:>2}. {r['unit']} {r['name'][:42]:<42} F={r['F']:.3f} days {r['start_day']}-{r['end_day']} cost {r['cost_eur']}")
    if exact:
        print(f"exact check (top {len(exact['units'])}): greedy gap {exact['greedy_gap_pct']} %")


if __name__ == "__main__":
    main()
