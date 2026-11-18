"""NACH - Normalised Angular Choice (space syntax) for the road segments of a bundled network extract.

Own implementation (no GPL/AGPL code is used or copied; cityseer is AGPL and is only recommended for
independent cross-checking). Method, following Hillier et al. (2012) and Penchev (2017):

* every network edge is one *segment* (a node of the segment graph);
* two segments are linked when they share a junction; the link cost is the *turn* between them
  (0 = straight on, 1 = 90 degrees, 2 = U-turn; DepthmapX convention, angle / 90);
* shortest *angular* paths are found from every segment (Dijkstra). Ties are broken by metric length through a
  tiny epsilon (1e-7 per metre), which also keeps Brandes' path counting well-defined;
* Choice CH(v)  = number of shortest angular paths between all pairs of other segments that pass through v
                  (Brandes' algorithm, each unordered pair counted once);
* TD(v)         = total angular depth from v to every reachable segment (TAD in Penchev 2017);
* NACH(v)       = log(CH + 1) / log(TD + 3).

Road direction (one-way) is ignored on purpose: NACH describes the *structure* of the street network, not traffic
rules. A metric radius can be set (`radius_m`); a path is cut once its metric length exceeds the radius
(the angular-shortest path is used, a standard approximation).

Usage:
    python scripts/nach.py data/gabrovo.json                       # writes data/gabrovo_nach.json
    python scripts/nach.py data/gabrovo.json --radius-m 5000
    python scripts/nach.py data/gabrovo.json --exclude-class residential living_street
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import os
import time
from datetime import datetime, timezone
from multiprocessing import Pool
from pathlib import Path
from typing import Any

import numpy as np

LOOKAHEAD_M = 30.0        # direction of a segment end is measured over (up to) this distance
TIE_BREAK_PER_M = 1e-7    # angular units added per metre of segment length
EPS = 1e-12
M_PER_DEG = 111320.0


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------
def _local_xy(points: list[list[float]], lat0: float) -> list[tuple[float, float]]:
    k = math.cos(math.radians(lat0))
    return [(p[1] * M_PER_DEG * k, p[0] * M_PER_DEG) for p in points]


def _end_direction(xy: list[tuple[float, float]]) -> tuple[float, float] | None:
    """Unit vector from xy[0] pointing along the polyline, measured over LOOKAHEAD_M."""
    x0, y0 = xy[0]
    travelled = 0.0
    prev = xy[0]
    for pt in xy[1:]:
        travelled += math.hypot(pt[0] - prev[0], pt[1] - prev[1])
        prev = pt
        if travelled >= LOOKAHEAD_M:
            break
    dx, dy = prev[0] - x0, prev[1] - y0
    norm = math.hypot(dx, dy)
    return None if norm < 1e-6 else (dx / norm, dy / norm)


def _turn_cost(d1: tuple[float, float], d2: tuple[float, float]) -> float:
    """Turn between two segments leaving the same junction: 0 straight on, 1 at 90 degrees, 2 for a U-turn."""
    cos_between = max(-1.0, min(1.0, d1[0] * d2[0] + d1[1] * d2[1]))   # angle between the two outward vectors
    between = math.degrees(math.acos(cos_between))
    return (180.0 - between) / 90.0


# ---------------------------------------------------------------------------
# Segment graph
# ---------------------------------------------------------------------------
def build_segment_graph(data: dict[str, Any], exclude_classes: set[str] | None = None):
    """Return (active, adjacency, length_m).

    active[i]     True when edge i takes part in the analysis
    adjacency[i]  list of (j, cost) where cost = turn(i -> j) + tie-break(length of j)
    length_m[i]   segment length in metres
    """
    nodes, edges = data["nodes"], data["edges"]
    lat0 = sum(n[0] for n in nodes) / len(nodes)
    exclude = exclude_classes or set()
    n_edges = len(edges)
    active = [False] * n_edges
    length_m = [0.0] * n_edges
    direction: list[dict[int, tuple[float, float]]] = [dict() for _ in range(n_edges)]
    incident: dict[int, list[int]] = {}

    for i, e in enumerate(edges):
        if e["a"] == e["b"] or e.get("highway") in exclude:
            continue
        shape = e.get("shape") or [nodes[e["a"]], nodes[e["b"]]]
        xy = _local_xy(shape, lat0)
        d_a = _end_direction(xy)
        d_b = _end_direction(xy[::-1])
        if d_a is None or d_b is None:
            continue
        active[i] = True
        length_m[i] = max(1.0, float(e["km"]) * 1000.0)
        direction[i] = {e["a"]: d_a, e["b"]: d_b}
        incident.setdefault(e["a"], []).append(i)
        incident.setdefault(e["b"], []).append(i)

    best: dict[tuple[int, int], float] = {}
    for node, segs in incident.items():
        for x in segs:
            for y in segs:
                if x != y:
                    cost = _turn_cost(direction[x][node], direction[y][node])
                    key = (x, y)
                    if key not in best or cost < best[key]:
                        best[key] = cost
    adjacency: list[list[tuple[int, float]]] = [[] for _ in range(n_edges)]
    for (x, y), cost in best.items():
        adjacency[x].append((y, cost + TIE_BREAK_PER_M * length_m[y]))
    return active, adjacency, length_m


# ---------------------------------------------------------------------------
# Brandes on the angular segment graph
# ---------------------------------------------------------------------------
_G: dict[str, Any] = {}


def _init_worker(adjacency, length_m, radius_m):
    _G["adj"], _G["len"], _G["radius"] = adjacency, length_m, radius_m


def _single_source(source: int, adj, length_m, radius_m):
    """Dijkstra from `source` + Brandes dependency accumulation. Returns (delta dict, total depth, reached)."""
    dist = {source: 0.0}
    metres = {source: 0.0}
    sigma = {source: 1.0}
    preds: dict[int, list[int]] = {source: []}
    done: set[int] = set()
    order: list[int] = []
    heap = [(0.0, source)]
    while heap:
        d, v = heapq.heappop(heap)
        if v in done:
            continue
        done.add(v)
        order.append(v)
        for w, cost in adj[v]:
            nd = d + cost
            nm = metres[v] + length_m[w]
            if radius_m is not None and nm > radius_m:
                continue
            old = dist.get(w)
            if old is None or nd < old - EPS:
                dist[w] = nd
                metres[w] = nm
                sigma[w] = sigma[v]
                preds[w] = [v]
                heapq.heappush(heap, (nd, w))
            elif abs(nd - old) <= EPS and w not in done:
                sigma[w] += sigma[v]
                preds[w].append(v)
    delta = {v: 0.0 for v in order}
    for w in reversed(order):
        coeff = (1.0 + delta[w]) / sigma[w]
        for v in preds[w]:
            delta[v] += sigma[v] * coeff
    depth = 0.0
    for v in order:
        depth += dist[v] - TIE_BREAK_PER_M * metres[v]     # pure angular depth, without the metric tie-break
    return delta, source, max(depth, 0.0), len(order) - 1


def _work(sources: list[int]):
    adj, length_m, radius_m = _G["adj"], _G["len"], _G["radius"]
    choice: dict[int, float] = {}
    depth: dict[int, tuple[float, int]] = {}
    for s in sources:
        delta, src, total, reached = _single_source(s, adj, length_m, radius_m)
        for v, val in delta.items():
            if v != src and val:
                choice[v] = choice.get(v, 0.0) + val
        depth[s] = (total, reached)
    return choice, depth


def nach(
    data: dict[str, Any],
    *,
    radius_m: float | None = None,
    exclude_classes: set[str] | None = None,
    workers: int | None = None,
) -> dict[str, Any]:
    """Compute choice, total depth and NACH for every edge of a network dict."""
    active, adjacency, length_m = build_segment_graph(data, exclude_classes)
    ids = [i for i, ok in enumerate(active) if ok]
    n_edges = len(data["edges"])
    workers = max(1, workers if workers is not None else (os.cpu_count() or 1))
    chunks = [ids[k::workers * 4] for k in range(workers * 4) if ids[k::workers * 4]]

    choice = np.zeros(n_edges)
    td = np.zeros(n_edges)
    reached = np.zeros(n_edges, dtype=int)
    if workers == 1 or len(ids) < 200:
        _init_worker(adjacency, length_m, radius_m)
        results = [_work(c) for c in chunks]
    else:
        with Pool(workers, initializer=_init_worker, initargs=(adjacency, length_m, radius_m)) as pool:
            results = pool.map(_work, chunks)
    for part_choice, part_depth in results:
        for v, val in part_choice.items():
            choice[v] += val
        for s, (total, count) in part_depth.items():
            td[s], reached[s] = total, count
    choice /= 2.0            # every unordered pair was counted from both ends
    values = np.zeros(n_edges)
    for i in ids:
        values[i] = math.log(choice[i] + 1.0) / math.log(td[i] + 3.0)
    return {"choice": choice, "total_depth": td, "reached": reached, "nach": values, "active": active}


def build_payload(data: dict[str, Any], result: dict[str, Any], *, radius_m, exclude_classes, seconds: float) -> dict[str, Any]:
    active = result["active"]
    vals = [float(v) for v, ok in zip(result["nach"], active) if ok]
    top = float(max(vals)) if vals else 0.0
    return {
        "schema": "resilience-nach-v1",
        "region": data.get("region"),
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "method": {
            "name": "NACH = log(CH+1) / log(TD+3), angular segment analysis",
            "turn_unit": "angle / 90 degrees (straight 0, right angle 1, U-turn 2)",
            "tie_break": f"{TIE_BREAK_PER_M} angular units per metre",
            "radius_m": radius_m,
            "excluded_classes": sorted(exclude_classes or []),
            "oneway_ignored": True,
            "label": "Modelled (structure of the OSM street network; not traffic)",
            "reference": "Hillier, Yang & Turner 2012; Penchev 2017, DOI 10.1515/cer-2016-0041",
        },
        "segments": int(sum(active)),
        "seconds": round(seconds, 1),
        "nach_max": round(top, 4),
        "edges": {
            "choice": [round(float(c), 2) for c in result["choice"]],
            "total_depth": [round(float(t), 2) for t in result["total_depth"]],
            "nach": [round(float(v), 4) for v in result["nach"]],
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("network", type=Path, help="network extract JSON, e.g. data/gabrovo.json")
    parser.add_argument("--out", type=Path, help="output JSON (default: <network>_nach.json)")
    parser.add_argument("--radius-m", type=float, default=None, help="metric radius (default: global, 'n')")
    parser.add_argument("--exclude-class", nargs="*", default=[], help="highway classes left out of the analysis")
    parser.add_argument("--workers", type=int, default=None)
    args = parser.parse_args()

    data = json.loads(args.network.read_text(encoding="utf-8"))
    t0 = time.monotonic()
    exclude = set(args.exclude_class)
    result = nach(data, radius_m=args.radius_m, exclude_classes=exclude, workers=args.workers)
    payload = build_payload(data, result, radius_m=args.radius_m, exclude_classes=exclude, seconds=time.monotonic() - t0)
    out = args.out or args.network.with_name(args.network.stem + "_nach.json")
    out.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{payload['segments']} segments in {payload['seconds']} s; NACH max {payload['nach_max']} -> {out}")


if __name__ == "__main__":
    main()
