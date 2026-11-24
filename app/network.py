"""Bridge-closure scenario: indirect (connectivity) cost of losing one crossing.

Uses a bundled OpenStreetMap road extract (see scripts/build_from_pbf.py). Every number is tagged:
observed = mapped OSM data, modelled = computed travel times, assumed = user inputs or fixed parameters.
"""
import hashlib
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
    def __init__(self, data, *, version: str | None = None):
        self.data = data
        self.version = version or hashlib.sha256(
            json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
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
        # A* heuristic: fewest minutes per straight-line km over all edges keeps it admissible and consistent
        rates = [e["min"] / gk for e in self.edges if (gk := geo.km(self.nodes[e["a"]], self.nodes[e["b"]])) > 1e-6]
        self._min_per_km = max(0.0, min(rates) * (1.0 - 1e-9)) if rates else 0.0

    def times(self, sources, closed=frozenset(), reverse=True):
        """Minutes from every node to its nearest source."""
        return self.tree(sources, closed, reverse)[0]

    def tree(self, sources, closed=frozenset(), reverse=True):
        """Shortest-path tree: (minutes, nearest source, edge towards that source) per node."""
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
                nt = t + self.edges[i]["min"]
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

    def _heuristic(self, node_idx: int, target_coords: list[list[float]]) -> float:
        if self._min_per_km <= 0.0:
            return 0.0
        pt = self.nodes[node_idx]
        return min(geo.km(pt, t) for t in target_coords) * self._min_per_km

    def astar_route(
        self,
        start: int,
        targets: set[int] | frozenset[int],
        closed: frozenset[int] = frozenset(),
    ) -> dict | None:
        """A* fastest route from start to the nearest of targets."""
        if not targets:
            return None
        target_coords = [self.nodes[t] for t in targets]
        best = {start: 0.0}
        prev: dict[int, tuple[int, int]] = {}
        queue = [(self._heuristic(start, target_coords), 0.0, start)]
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
                return {
                    "minutes": d,
                    "km": sum(float(self.edges[ei].get("km") or 0.0) for _, ei in seq),
                    "target": u,
                    "path": seq,
                    "nodes_explored": explored,
                }
            for v, ei in self.forward[u]:
                if ei in closed:
                    continue
                nd = d + self.edges[ei]["min"]
                if nd < best.get(v, math.inf):
                    best[v] = nd
                    prev[v] = (u, ei)
                    heapq.heappush(queue, (nd + self._heuristic(v, target_coords), nd, v))
        return None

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
        closed = frozenset(closed)
        for i in self.crossings[crossing_id]["edges"]:
            for a, b in self._edge_directions(i):
                step = self._edge_or_corridor_detour(i, a, b, closed)
                if step is None:
                    return None
                worst = max(worst, step[0])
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

    def _is_pocket(
        self, start: int, closed_indices: frozenset[int], *, forward: bool, targets: frozenset[int] = frozenset(), limit: int = 64
    ) -> bool:
        """True if at most `limit` nodes are reachable from `start` (forward) or can reach it (backward) without closed
        edges and none of them is a target: traffic cannot leave or enter there, e.g. a one-way loop ending at the closure."""
        adj = self.forward if forward else self.backward
        seen = {start}
        stack = [start]
        while stack:
            u = stack.pop()
            for nxt, ei in adj[u]:
                if ei in closed_indices or nxt in seen:
                    continue
                if nxt in targets:
                    return False
                seen.add(nxt)
                if len(seen) > limit:
                    return False
                stack.append(nxt)
        return True

    def _closed_boundary_walk(
        self,
        start_node: int,
        exclude_ei: int,
        closed_indices: frozenset[int],
        *,
        reverse: bool,
        targets: frozenset[int] = frozenset(),
    ) -> dict[int, tuple[float, float]]:
        """(minutes, km) to the nodes where traffic can leave the route upstream (reverse=True) or rejoin it
        downstream (reverse=False) on an open edge that is not part of the walked route.

        Until such a node is reached the walk follows closed edges and one-way carriageway approaches/egresses
        (never open two-way roads), so a pass-through node on a one-way carriageway, or a junction whose only exit
        is a small pocket back to the closure, is not mistaken for a dead end without bridging disconnected
        two-way islands across another closed link.
        """
        walk_adj = self.backward if reverse else self.forward
        exit_adj = self.forward if reverse else self.backward
        dist: dict[int, tuple[float, float]] = {start_node: (0.0, 0.0)}
        pq = [(0.0, 0.0, start_node)]
        boundaries: dict[int, tuple[float, float]] = {}
        visited = 0
        while pq and visited < 64:
            m, km, u = heapq.heappop(pq)
            if m > dist[u][0]:
                continue
            visited += 1
            if any(ei not in closed_indices and nxt not in dist for nxt, ei in exit_adj[u]) and not self._is_pocket(
                u, closed_indices, forward=reverse, targets=targets
            ):
                boundaries[u] = (m, km)
                continue
            for nxt, nei in walk_adj[u]:
                if nei == exclude_ei:
                    continue
                ne = self.edges[nei]
                if nei not in closed_indices and not ne["oneway"]:
                    continue
                nm = m + ne["min"]
                nkm = km + float(ne.get("km") or 0.0)
                if nxt not in dist or nm < dist[nxt][0]:
                    dist[nxt] = (nm, nkm)
                    heapq.heappush(pq, (nm, nkm, nxt))
        return boundaries

    def _edge_or_corridor_detour(
        self,
        ei: int,
        a: int,
        b: int,
        closed_indices: frozenset[int],
    ) -> tuple[float, float, int, bool] | None:
        e = self.edges[ei]
        ekm = float(e.get("km") or 0.0)
        v_bounds = self._closed_boundary_walk(b, ei, closed_indices, reverse=False, targets=frozenset({a}))
        u_bounds = self._closed_boundary_walk(a, ei, closed_indices, reverse=True, targets=frozenset(v_bounds) | {b})
        if u_bounds == {a: (0.0, 0.0)} and v_bounds == {b: (0.0, 0.0)}:
            res = self.astar_route(a, {b}, closed_indices)
            if res is None:
                return None
            return max(0.0, res["minutes"] - e["min"]), max(0.0, res["km"] - ekm), res["nodes_explored"], False
        if not u_bounds or not v_bounds:
            return None
        v_targets = set(v_bounds.keys())
        best_choice = None
        explored = 0
        for u_nd, (um, ukm) in sorted(u_bounds.items(), key=lambda kv: kv[1][0])[:3]:
            other_targets = v_targets - {u_nd}
            if not other_targets:
                continue
            res = self.astar_route(u_nd, other_targets, closed_indices)
            explored += res["nodes_explored"] if res else 0
            if res is None:
                continue
            vm, vkm = v_bounds[res["target"]]
            d_min = max(0.0, res["minutes"] - (um + e["min"] + vm))
            d_km = max(0.0, res["km"] - (ukm + ekm + vkm))
            cand = (d_min, d_km, explored, True)
            if best_choice is None or cand[0] < best_choice[0]:
                best_choice = cand
        return best_choice

    def detour_metrics(
        self,
        closed_indices: frozenset[int],
        max_pairs: int | None = 40,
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
                step = self._edge_or_corridor_detour(ei, a, b, closed_indices)
                if step is None:
                    edge_min = None
                    break
                d_min, d_km, nodes_n, used_byp = step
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
        if not mapped:
            raise ValueError(f"Crossings {', '.join(crossing_ids)} have no counterpart in this region.")
        return mapped


    def trace_tier1_polyline(
        self, place_name: str, closed: frozenset[int], *, target_facilities: list[dict] | None = None
    ) -> tuple[float | None, str | None, list[list[float]]]:
        """Trace A* shortest-path road coordinates from a place to nearest Tier 1 emergency facility."""
        place = next((p for p in self.data["places"] if p["name"] == place_name), None)
        if not place:
            return None, None, []
        if target_facilities is None:
            services = self.data.get("services") or []
            target_facilities = [f for f in services if f.get("tier") == "life_critical"]
            if not target_facilities:
                target_facilities = self.data.get("hospitals", [])
        t1 = {f["node"]: f["name"] for f in target_facilities}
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


def region_crossings(base_net: Network, region: str, net: Network, crossing_ids: list[str] | None) -> list[str] | None:
    """Crossing IDs restart at X001 in every extract: map burgas_south IDs only onto its own variants."""
    if not crossing_ids or not region.startswith("burgas_south"):
        return crossing_ids
    return base_net.map_crossings_by_way(net, crossing_ids)


def load(path=DATA):
    return _load(Path(path).resolve())


@lru_cache(maxsize=8)
def _load(path: Path) -> Network:
    raw = path.read_bytes()
    file_sha256 = hashlib.sha256(raw).hexdigest()
    return Network(json.loads(raw.decode("utf-8")), version=file_sha256)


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
