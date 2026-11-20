"""Bridge-closure scenario: indirect (connectivity) cost of losing one crossing.

Uses a bundled OpenStreetMap road extract (see build_network.py). Every number is tagged:
observed = mapped OSM data, modelled = computed travel times, assumed = user inputs or fixed parameters.
"""
import heapq
import json
import math
from functools import lru_cache
from pathlib import Path

from . import geo

DATA = Path(__file__).resolve().parent.parent / "data" / "burgas_south.json"
NETWORKS = {
    "burgas_south": DATA,
    "burgas_south_rezovo": DATA.parent / "burgas_south_rezovo.json",
    "burgas_south_4x4_tracks": DATA.parent / "burgas_south_4x4_tracks.json",
    "burgas_south_all_roads": DATA.parent / "burgas_south_all_roads.json",
    "emsr738": DATA.parent / "emsr738_yambol_burgas.json",
    "gabrovo": DATA.parent / "gabrovo.json",
}
REGIONAL_HOSPITAL = "УМБАЛ Бургас"


class Network:
    def __init__(self, data):
        self.data = data
        self.nodes = data["nodes"]
        self.edges = data["edges"]
        self.crossings = {c["id"]: c for c in data["crossings"]}
        self.forward = [[] for _ in self.nodes]
        self.backward = [[] for _ in self.nodes]
        for i, e in enumerate(self.edges):
            self.forward[e["a"]].append((e["b"], i))
            self.backward[e["b"]].append((e["a"], i))
            if not e["oneway"]:
                self.forward[e["b"]].append((e["a"], i))
                self.backward[e["a"]].append((e["b"], i))
        regional_name = data.get("regional_hospital", REGIONAL_HOSPITAL)
        self.regional = [h for h in data["hospitals"] if h["name"] == regional_name]
        # Precompute exact (edge_min, edge_km, geo_km) tuples for triangle-inequality-proven A* bounds
        self._edge_spans = []
        max_spd = 100.0
        for e in self.edges:
            em = float(e.get("min") or 0.0)
            ek = float(e.get("km") or 0.0)
            gk = geo.km(self.nodes[e["a"]], self.nodes[e["b"]])
            if gk > 1e-6:
                self._edge_spans.append((em, ek, gk))
            if em > 0:
                span_km = max(ek, gk)
                max_spd = max(max_spd, span_km / (em / 60.0))
        self.max_speed_kmh = max_spd * 1.05
        self._rate_cache = {}

    def _heuristic_rate(self, weight_min: float = 1.0, weight_km: float = 0.0) -> float:
        """Tightest admissible & consistent cost/geo_km lower bound via triangle inequality."""
        if weight_min < 0 or weight_km < 0 or not self._edge_spans:
            return 0.0
        key = (round(weight_min, 10), round(weight_km, 10))
        if key in self._rate_cache:
            return self._rate_cache[key]
        rate = min((weight_min * em + weight_km * ek) / gk for em, ek, gk in self._edge_spans)
        tight = max(0.0, rate * (1.0 - 1e-9))
        if len(self._rate_cache) > 32:
            self._rate_cache.clear()
        self._rate_cache[key] = tight
        return tight

    def times(self, sources, closed=frozenset(), reverse=True, *, weight_min: float = 1.0, weight_km: float = 0.0):
        """Shortest-path cost from every node to nearest source (minutes when weight_min=1, weight_km=0)."""
        return self.tree(sources, closed, reverse, weight_min=weight_min, weight_km=weight_km)[0]

    def tree(self, sources, closed=frozenset(), reverse=True, *, weight_min: float = 1.0, weight_km: float = 0.0):
        """Shortest-path tree: (cost, nearest source, edge towards that source) per node."""
        adjacency = self.backward if reverse else self.forward
        best = {s: 0.0 for s in sources}
        origin = {s: s for s in sources}
        via = {}
        queue = [(0.0, s) for s in sources]
        heapq.heapify(queue)
        while queue:
            t, n = heapq.heappop(queue)
            if t > best.get(n, math.inf):
                continue
            for m, i in adjacency[n]:
                if i in closed:
                    continue
                e = self.edges[i]
                w = weight_min * e["min"] + weight_km * float(e.get("km") or 0.0)
                nt = t + w
                if nt < best.get(m, math.inf):
                    best[m] = nt
                    origin[m] = origin[n]
                    via[m] = (i, n)
                    heapq.heappush(queue, (nt, m))
        return best, origin, via

    def roads(self, node, via, limit=6):
        """Road numbers along the path from node to its source, in travel order (names if unnumbered)."""
        names = []
        while node in via:
            edge, node = via[node]
            road = self.edges[edge].get("road")
            if road and road not in names and road not in ("unclassified", "tertiary", "residential"):
                names.append(road)
        refs = [n for n in names if any(ch.isdigit() for ch in n)]
        return (refs or names)[:limit]

    def _heuristic_cost(self, node_idx: int, target_coords: list[list[float]], rate: float) -> float:
        """Admissible & consistent lower bound on weighted cost using geodesic distance * min_rate."""
        if not target_coords or rate <= 0.0:
            return 0.0
        pt = self.nodes[node_idx]
        min_km = min(geo.km(pt, t) for t in target_coords)
        return min_km * rate

    def astar_route(
        self,
        start: int,
        targets: set[int] | frozenset[int],
        closed: frozenset[int] = frozenset(),
        *,
        weight_min: float = 1.0,
        weight_km: float = 0.0,
    ) -> dict | None:
        """A* shortest-path route minimizing weight_min * minutes + weight_km * km."""
        if not targets:
            return None
        rate = self._heuristic_rate(weight_min, weight_km)
        target_coords = [self.nodes[t] for t in targets]
        best = {start: 0.0}
        prev: dict[int, tuple[int, int]] = {}
        queue = [(self._heuristic_cost(start, target_coords, rate), 0.0, start)]
        explored = 0
        while queue:
            _, d, u = heapq.heappop(queue)
            if d > best.get(u, math.inf):
                continue
            explored += 1
            if u in targets:
                seq: list[tuple[int, int]] = []
                cur = u
                while cur in prev:
                    p_nd, ei = prev[cur]
                    seq.append((p_nd, ei))
                    cur = p_nd
                seq.reverse()
                total_min = sum(self.edges[ei]["min"] for _, ei in seq)
                total_km = sum(float(self.edges[ei].get("km") or 0.0) for _, ei in seq)
                return {
                    "minutes": total_min,
                    "km": total_km,
                    "cost": d,
                    "target": u,
                    "path": seq,
                    "nodes_explored": explored,
                    "heuristic_rate": rate,
                }
            for v, ei in self.forward[u]:
                if ei in closed:
                    continue
                e = self.edges[ei]
                w = weight_min * e["min"] + weight_km * float(e.get("km") or 0.0)
                nd = d + w
                if nd < best.get(v, math.inf):
                    best[v] = nd
                    prev[v] = (u, ei)
                    heapq.heappush(queue, (nd + self._heuristic_cost(v, target_coords, rate), nd, v))
        return None

    def gc_route(
        self,
        start: int,
        targets: set[int] | frozenset[int],
        closed: frozenset[int] = frozenset(),
        *,
        vot_eur_per_h: float = 12.5,
        voc_eur_per_km: float = 0.28,
    ) -> dict | None:
        """A* shortest route minimizing Generalized Travel Cost GC = VOT*(min/60) + VOC*km."""
        return self.astar_route(
            start,
            targets,
            closed,
            weight_min=float(vot_eur_per_h) / 60.0,
            weight_km=float(voc_eur_per_km),
        )

    def closed_edges(self, ids):
        unknown = [x for x in ids if x not in self.crossings]
        if unknown or not ids:
            raise ValueError(f"Unknown crossing id: {', '.join(unknown) or '(none)'}")
        return frozenset(i for x in ids for i in self.crossings[x]["edges"])

    def _edge_directions(self, ei: int) -> list[tuple[int, int]]:
        e = self.edges[ei]
        return [(e["a"], e["b"])] + ([] if e["oneway"] else [(e["b"], e["a"])])

    def detour(self, crossing_id, closed):
        """Extra minutes for a vehicle that would have used this crossing via A* shortest alternative route."""
        worst = 0.0
        for i in self.crossings[crossing_id]["edges"]:
            e = self.edges[i]
            for a, b in self._edge_directions(i):
                res = self.astar_route(a, {b}, closed)
                if res is None:
                    return None
                worst = max(worst, res["minutes"] - e["min"])
        return round(worst, 1)

    @staticmethod
    def _edge_priority(e: dict) -> int:
        road = str(e.get("road") or "").lower()
        hw = str(e.get("highway") or "").lower()
        if "motorway" in (road, hw):
            return 0
        if "trunk" in (road, hw):
            return 1
        if "primary" in (road, hw) or (road.isdigit() and len(road) == 1):
            return 2
        if "secondary" in (road, hw) or (road.isdigit() and len(road) == 2):
            return 3
        if "tertiary" in (road, hw) or road.isdigit():
            return 4
        if "unclassified" in (road, hw):
            return 5
        if "residential" in (road, hw):
            return 6
        return 7

    def _closed_boundary_walk(
        self,
        start_node: int,
        exclude_ei: int,
        closed_indices: frozenset[int],
        open_nodes: set[int],
        *,
        reverse: bool,
        weight_min: float,
        weight_km: float,
    ) -> dict[int, tuple[float, float, float]]:
        """Walk along closed edges to find reachable open-graph boundary nodes and baseline cost/min/km."""
        if start_node in open_nodes:
            return {start_node: (0.0, 0.0, 0.0)}
        adj = self.backward if reverse else self.forward
        dist: dict[int, tuple[float, float, float]] = {start_node: (0.0, 0.0, 0.0)}
        pq = [(0.0, 0.0, 0.0, start_node)]
        boundaries: dict[int, tuple[float, float, float]] = {}
        visited = 0
        while pq and visited < 64:
            cost, m, km, u = heapq.heappop(pq)
            if cost > dist[u][0]:
                continue
            visited += 1
            if u in open_nodes:
                boundaries[u] = (cost, m, km)
                continue
            for nxt, nei in adj[u]:
                if nei == exclude_ei or nei not in closed_indices:
                    continue
                ne = self.edges[nei]
                nc = cost + weight_min * ne["min"] + weight_km * float(ne.get("km") or 0.0)
                nm = m + ne["min"]
                nkm = km + float(ne.get("km") or 0.0)
                if nxt not in dist or nc < dist[nxt][0]:
                    dist[nxt] = (nc, nm, nkm)
                    heapq.heappush(pq, (nc, nm, nkm, nxt))
        return boundaries

    def _edge_or_corridor_detour(
        self,
        ei: int,
        a: int,
        b: int,
        closed_indices: frozenset[int],
        open_nodes: set[int],
        *,
        weight_min: float,
        weight_km: float,
    ) -> tuple[float, float, float, int, bool] | None:
        e = self.edges[ei]
        ekm = float(e.get("km") or 0.0)
        ecost = weight_min * e["min"] + weight_km * ekm
        if a in open_nodes and b in open_nodes:
            res = self.astar_route(a, {b}, closed_indices, weight_min=weight_min, weight_km=weight_km)
            if res is None:
                return None
            return (
                max(0.0, res["minutes"] - e["min"]),
                max(0.0, res["km"] - ekm),
                max(0.0, res["cost"] - ecost),
                res["nodes_explored"],
                False,
            )
        u_bounds = self._closed_boundary_walk(
            a, ei, closed_indices, open_nodes, reverse=True, weight_min=weight_min, weight_km=weight_km
        )
        v_bounds = self._closed_boundary_walk(
            b, ei, closed_indices, open_nodes, reverse=False, weight_min=weight_min, weight_km=weight_km
        )
        if not u_bounds or not v_bounds:
            return None
        v_targets = set(v_bounds.keys())
        best_choice = None
        explored = 0
        for u_nd, (uc, um, ukm) in sorted(u_bounds.items(), key=lambda kv: kv[1][0])[:3]:
            other_targets = v_targets - {u_nd}
            if not other_targets:
                continue
            res = self.astar_route(u_nd, other_targets, closed_indices, weight_min=weight_min, weight_km=weight_km)
            explored += res["nodes_explored"] if res else 0
            if res is None:
                continue
            vc, vm, vkm = v_bounds[res["target"]]
            d_cost = max(0.0, res["cost"] - (uc + ecost + vc))
            d_min = max(0.0, res["minutes"] - (um + e["min"] + vm))
            d_km = max(0.0, res["km"] - (ukm + ekm + vkm))
            cand = (d_min, d_km, d_cost, explored, True)
            if best_choice is None or cand[0] < best_choice[0]:
                best_choice = cand
        return best_choice

    def detour_metrics(
        self,
        closed_indices: frozenset[int],
        max_pairs: int | None = 40,
        *,
        weight_min: float = 1.0,
        weight_km: float = 0.0,
    ) -> dict:
        """Compute A* shortest-alternative detour minutes, extra km, corridor bypasses, and nodes explored."""
        if not closed_indices:
            return {
                "max_detour_min": 0.0,
                "max_detour_km": 0.0,
                "reroutable_edges": 0,
                "severed_edges": 0,
                "corridor_bypasses": 0,
                "evaluated_edge_pairs": 0,
                "truncated": False,
                "road_classes": [],
                "astar_nodes_explored": 0,
                "algorithm": "A*",
            }
        open_nodes = {
            u for u in range(len(self.nodes))
            if any(ei not in closed_indices for _, ei in self.forward[u])
        }
        worst_min: float | None = None
        worst_km: float | None = None
        reroutable = severed = corridor_bypasses = explored = 0
        truncated = False
        road_classes: list[str] = []
        seen_pairs: set[tuple[int, int]] = set()
        prioritized = sorted(closed_indices, key=lambda ei: (self._edge_priority(self.edges[ei]), ei))
        for ei in prioritized:
            e = self.edges[ei]
            pair = (min(e["a"], e["b"]), max(e["a"], e["b"]))
            if pair in seen_pairs:
                continue
            if max_pairs is not None and len(seen_pairs) >= max_pairs:
                truncated = True
                break
            seen_pairs.add(pair)
            if e.get("road"):
                road_classes.append(str(e["road"]))
            edge_min: float | None = 0.0
            edge_km = 0.0
            edge_bypass = False
            for a, b in self._edge_directions(ei):
                step = self._edge_or_corridor_detour(
                    ei, a, b, closed_indices, open_nodes, weight_min=weight_min, weight_km=weight_km
                )
                if step is None:
                    edge_min = None
                    break
                d_min, d_km, _, nodes_n, used_byp = step
                explored += nodes_n
                edge_min = max(edge_min, d_min)
                edge_km = max(edge_km, d_km)
                edge_bypass = edge_bypass or used_byp
            if edge_min is None:
                severed += 1
            else:
                reroutable += 1
                if edge_bypass:
                    corridor_bypasses += 1
                worst_min = edge_min if worst_min is None else max(worst_min, edge_min)
                worst_km = edge_km if worst_km is None else max(worst_km, edge_km)
        return {
            "max_detour_min": round(worst_min, 1) if worst_min is not None else None,
            "max_detour_km": round(worst_km, 2) if worst_km is not None else None,
            "reroutable_edges": reroutable,
            "severed_edges": severed,
            "corridor_bypasses": corridor_bypasses,
            "evaluated_edge_pairs": len(seen_pairs),
            "truncated": truncated,
            "road_classes": road_classes,
            "astar_nodes_explored": explored,
            "algorithm": "A*",
        }

    def od_detour_summary(
        self,
        closed_indices: frozenset[int],
        *,
        vot_eur_per_h: float = 12.5,
        voc_eur_per_km: float = 0.28,
    ) -> dict:
        """Population-weighted O-D Generalized Cost (GC) impact from settlements to regional hubs."""
        t1_nodes = [f["node"] for f in (self.data.get("services") or []) if f.get("tier") == "life_critical"]
        hosp_nodes = [h["node"] for h in (self.data.get("hospitals") or [])]
        hubs = list(dict.fromkeys(t1_nodes + hosp_nodes))
        if not hubs and self.data.get("places"):
            top_place = max(self.data["places"], key=lambda p: float(p.get("population") or 0.0))
            hubs = [top_place["node"]]
        if not hubs:
            return {
                "reroutable_pop": 0, "severed_pop": 0, "unaffected_pop": 0,
                "weighted_detour_min": 0.0, "weighted_extra_km": 0.0,
                "weighted_gc_delta_eur": 0.0, "settlements_evaluated": 0,
            }
        w_min = float(vot_eur_per_h) / 60.0
        w_km = float(voc_eur_per_km)
        base_gc, _, via_base = self.tree(hubs, frozenset(), reverse=True, weight_min=w_min, weight_km=w_km)
        scen_gc, _, via_scen = self.tree(hubs, closed_indices, reverse=True, weight_min=w_min, weight_km=w_km)

        def _path_totals(node: int, via_map: dict) -> tuple[float, float]:
            tot_m = tot_k = 0.0
            seen = set()
            while node in via_map and node not in seen:
                seen.add(node)
                ei, node = via_map[node]
                e = self.edges[ei]
                tot_m += e["min"]
                tot_k += float(e.get("km") or 0.0)
            return tot_m, tot_k

        reroutable_pop = severed_pop = unaffected_pop = 0
        sum_dm = sum_dk = sum_dgc = 0.0
        for p in self.data.get("places", []):
            pop = int(p.get("population") or 0)
            nd = p["node"]
            if nd not in base_gc or pop <= 0:
                continue
            if nd not in scen_gc:
                severed_pop += pop
                continue
            dgc = max(0.0, scen_gc[nd] - base_gc[nd])
            if dgc <= 1e-6:
                unaffected_pop += pop
                continue
            m0, k0 = _path_totals(nd, via_base)
            m1, k1 = _path_totals(nd, via_scen)
            reroutable_pop += pop
            sum_dm += pop * max(0.0, m1 - m0)
            sum_dk += pop * max(0.0, k1 - k0)
            sum_dgc += pop * dgc

        return {
            "reroutable_pop": reroutable_pop,
            "severed_pop": severed_pop,
            "unaffected_pop": unaffected_pop,
            "weighted_detour_min": round(sum_dm / reroutable_pop, 2) if reroutable_pop else 0.0,
            "weighted_extra_km": round(sum_dk / reroutable_pop, 2) if reroutable_pop else 0.0,
            "weighted_gc_delta_eur": round(sum_dgc / reroutable_pop, 2) if reroutable_pop else 0.0,
            "settlements_evaluated": len(self.data.get("places", [])),
        }

    def map_crossings_by_way(self, target_net: "Network", crossing_ids: list[str]) -> list[str]:
        """Map this network's crossing IDs onto an extended extract via shared OSM way IDs."""
        if target_net is self:
            return crossing_ids
        target_ways = set()
        for cid in crossing_ids:
            if cid not in self.crossings:
                raise ValueError(f"Unknown crossing id: {cid}")
            for ei in self.crossings[cid]["edges"]:
                target_ways.add(self.edges[ei]["way"])
        mapped = [
            c["id"] for c in target_net.data["crossings"]
            if any(target_net.edges[ei]["way"] in target_ways for ei in c["edges"])
        ]
        return mapped or crossing_ids

    def trace_tier1_polyline(self, place_name: str, closed: frozenset[int]) -> tuple[float | None, str | None, list[list[float]]]:
        """Trace A* shortest-path road coordinates from a place to nearest Tier 1 emergency facility."""
        place = next((p for p in self.data["places"] if p["name"] == place_name), None)
        if not place:
            return None, None, []
        services = self.data.get("services") or []
        t1 = {f["node"]: f["name"] for f in services if f["tier"] == "life_critical"}
        if not t1:
            t1 = {h["node"]: h["name"] for h in self.data.get("hospitals", [])}
        res = self.astar_route(place["node"], set(t1.keys()), closed)
        if not res:
            return None, None, []
        coords: list[list[float]] = []
        for p_nd, ei in res["path"]:
            e = self.edges[ei]
            shp = list(e.get("shape") or [self.nodes[e["a"]], self.nodes[e["b"]]])
            if self.nodes[p_nd] != shp[0] and e["b"] == p_nd:
                shp.reverse()
            coords.extend(shp[1:] if coords else shp)
        return round(res["minutes"], 1), t1[res["target"]], coords


@lru_cache(maxsize=8)
def load(path=DATA):
    return Network(json.loads(Path(path).read_text(encoding="utf-8")))


def load_region(region_key: str = "burgas_south") -> Network:
    path = NETWORKS.get(region_key)
    if not path or not path.exists():
        raise ValueError(f"Unknown or unavailable network extract: {region_key}")
    return load(path)


def _trace_used_edges(places, via):
    used = set()
    seen = set()
    for p in places:
        n = p["node"]
        while n in via and n not in seen:
            seen.add(n)
            edge, n = via[n]
            used.add(edge)
    return used


def _score_crossing_closure(net, c, used_h, used_r, hospitals, regional, base_h, base_r, base_rows):
    closed = net.closed_edges([c["id"]])
    need_h = any(i in used_h for i in closed)
    need_r = any(i in used_r for i in closed)
    lost = cut = affected = 0
    if need_h or need_r:
        scen_h = net.times(hospitals, closed) if need_h else base_h
        scen_r = net.times(regional, closed) if need_r else base_r
        for node, pop, a, ra in base_rows:
            val_b = scen_h.get(node) if need_h else a
            b = None if val_b is None else round(val_b, 1)
            val_rb = scen_r.get(node) if need_r else ra
            rb = None if val_rb is None else round(val_rb, 1)
            disc = b is None and a is not None
            hd = None if b is None or a is None else round(b - a, 1)
            rd = None if rb is None or ra is None else round(rb - ra, 1)
            if a is not None and a <= 30 and (b is None or b > 30) and pop:
                lost += pop
            if disc:
                cut += pop
            if disc or (hd or 0) >= 1 or (rd or 0) >= 1:
                affected += 1
    return {k: c[k] for k in ("id", "name", "road", "lat", "lon", "length_m")} | {
        "population_losing_access": lost,
        "population_disconnected": cut,
        "settlements_affected": affected,
    }


@lru_cache(maxsize=8)
def _ranked(net):
    """Rank crossings by 24h closure impact, computing baseline trees once and pruning unused crossings."""
    hospitals = [h["node"] for h in net.data["hospitals"]]
    regional = [h["node"] for h in net.regional]
    base_h, _, via_h = net.tree(hospitals)
    base_r, _, via_r = net.tree(regional)
    places = net.data["places"]
    used_h = _trace_used_edges(places, via_h)
    used_r = _trace_used_edges(places, via_r)
    base_rows = [
        (
            p["node"],
            p["population"] or 0,
            None if base_h.get(p["node"]) is None else round(base_h[p["node"]], 1),
            None if base_r.get(p["node"]) is None else round(base_r[p["node"]], 1),
        )
        for p in places
    ]
    rows = [
        _score_crossing_closure(net, c, used_h, used_r, hospitals, regional, base_h, base_r, base_rows)
        for c in net.data["crossings"]
    ]
    return sorted(rows, key=lambda r: (-r["population_disconnected"], -r["population_losing_access"],
                                       -r["settlements_affected"], r["id"]))


def bridges(net=None):
    net = net or load()
    d = net.data
    return {"region": d["region"], "source": d["source"], "built_at": d["built_at"],
            "crossings": _ranked(net),
            "ranking": "Ordered by modelled consequence of a 24-hour closure (people cut off, then people losing 30-minute hospital access).",
            "note": "Bridge positions are mapped in OpenStreetMap. Their structural condition is not known."}


def _number(value, name, low, high):
    if value in (None, ""):
        return None
    number = float(value)
    if not low <= number <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return number


def scenario(ids, hours=24, threshold=30, journeys=None, occupancy=None, value_of_time=None, net=None):
    net = net or load()
    hours = _number(hours, "hours", 1, 720)
    threshold = _number(threshold, "threshold", 5, 180)
    journeys = _number(journeys, "journeys", 0, 200000)
    occupancy = _number(occupancy, "occupancy", 1, 5)
    value_of_time = _number(value_of_time, "value_of_time", 0, 200)
    closed = net.closed_edges(ids)
    hospitals = [h["node"] for h in net.data["hospitals"]]
    regional = [h["node"] for h in net.regional]
    base_h = net.times(hospitals)
    scen_h, scen_origin, scen_via = net.tree(hospitals, closed)
    names = {}
    for h in net.data["hospitals"]:
        names.setdefault(h["node"], h["name"])
    base_r, scen_r = net.times(regional), net.times(regional, closed)

    def minutes(table, node):
        value = table.get(node)
        return None if value is None else round(value, 1)

    settlements, lost, cut, people_cut = [], 0, [], 0
    for p in net.data["places"]:
        row = {"name": p["name"], "lat": p["lat"], "lon": p["lon"], "population": p["population"],
               "hospital_before": minutes(base_h, p["node"]), "hospital_after": minutes(scen_h, p["node"]),
               "regional_before": minutes(base_r, p["node"]), "regional_after": minutes(scen_r, p["node"])}
        a, b = row["hospital_before"], row["hospital_after"]
        row["disconnected"] = b is None and a is not None
        row["hospital_delta"] = None if b is None or a is None else round(b - a, 1)
        ra, rb = row["regional_before"], row["regional_after"]
        row["regional_delta"] = None if rb is None or ra is None else round(rb - ra, 1)
        row["lost_access"] = a is not None and a <= threshold and (b is None or b > threshold)
        if row["lost_access"] and p["population"]:
            lost += p["population"]
        if row["disconnected"]:
            cut.append(p["name"])
            people_cut += p["population"] or 0
        if row["disconnected"] or (row["hospital_delta"] or 0) >= 1 or (row["regional_delta"] or 0) >= 1:
            if b is not None:
                row["hospital_after_name"] = names[scen_origin[p["node"]]]
                row["route_after"] = net.roads(p["node"], scen_via)
            settlements.append(row)
    settlements.sort(key=lambda r: (not r["disconnected"], -(r["hospital_delta"] or 0), -(r["regional_delta"] or 0)))

    detours = {x: net.detour(x, closed) for x in ids}
    person_hours = cost = None
    if journeys is not None and occupancy is not None and all(v is not None for v in detours.values()):
        person_hours = round(journeys * hours / 24 * occupancy * max(detours.values()) / 60)
        if value_of_time is not None:
            cost = round(person_hours * value_of_time)
    return {
        "closed": [{k: net.crossings[x][k] for k in ("id", "name", "road", "lat", "lon")} | {"detour_min": detours[x]}
                   for x in ids],
        "wording": f"Assume {'this crossing is' if len(ids) == 1 else 'these crossings are'} closed for {hours:g} hours.",
        "observed": {"settlements_in_region": len(net.data["places"]),
                     "hospital_records": len(net.data["hospitals"]),
                     "population_source": "OpenStreetMap population tags (census-derived, may be outdated)"},
        "modelled": {"settlements_affected": len(settlements),
                     "population_losing_access": lost,
                     "threshold_min": threshold,
                     "disconnected_settlements": cut,
                     "population_disconnected": people_cut,
                     "person_hours_lost": person_hours,
                     "value_of_time_eur": cost},
        "assumed": {"closure_hours": hours, "daily_journeys": journeys, "occupancy": occupancy,
                    "value_of_time_eur_per_hour": value_of_time,
                    "speeds_kmh": net.data["speeds_kmh"],
                    "notes": ["Only roads classed unclassified and above are modelled; local streets or tracks may still offer a way through.",
                              "Free-flow speeds by road class; no congestion or ferry alternatives.",
                              "Hospital records are OSM amenity=hospital; emergency capability is not verified.",
                              "Person-hours are only computed from journeys and occupancy that you supply.",
                              "Disconnected journeys are reported separately, never as infinite hours."]},
        "settlements": settlements,
    }
