"""Bridge-closure scenario: indirect (connectivity) cost of losing one crossing.

Uses a bundled OpenStreetMap road extract (see build_network.py). Every number is tagged:
observed = mapped OSM data, modelled = computed travel times, assumed = user inputs or fixed parameters.
"""
import heapq
import json
import math
from functools import lru_cache
from pathlib import Path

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

    def times(self, sources, closed=frozenset(), reverse=True):
        """Minutes from every node to the nearest source (reverse graph) or from sources outward."""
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

    def closed_edges(self, ids):
        unknown = [x for x in ids if x not in self.crossings]
        if unknown or not ids:
            raise ValueError(f"Unknown crossing id: {', '.join(unknown) or '(none)'}")
        return frozenset(i for x in ids for i in self.crossings[x]["edges"])

    def detour(self, crossing_id, closed):
        """Extra minutes for a vehicle that would have used this crossing (worst direction)."""
        worst = 0.0
        for i in self.crossings[crossing_id]["edges"]:
            e = self.edges[i]
            for a, b in [(e["a"], e["b"])] + ([] if e["oneway"] else [(e["b"], e["a"])]):
                t = self.times([a], closed, reverse=False).get(b)
                if t is None:
                    return None
                worst = max(worst, t - e["min"])
        return round(worst, 1)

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
        """Trace shortest-path road coordinates from a place to nearest Tier 1 emergency facility."""
        place = next((p for p in self.data["places"] if p["name"] == place_name), None)
        if not place:
            return None, None, []
        services = self.data.get("services") or []
        t1 = {f["node"]: f["name"] for f in services if f["tier"] == "life_critical"}
        if not t1:
            t1 = {h["node"]: h["name"] for h in self.data.get("hospitals", [])}
        best = {place["node"]: 0.0}
        prev: dict[int, tuple[int, int]] = {}
        pq = [(0.0, place["node"])]
        while pq:
            d, u = heapq.heappop(pq)
            if u in t1:
                seq: list[tuple[int, int]] = []
                cur = u
                while cur in prev:
                    p_nd, ei = prev[cur]
                    seq.append((p_nd, ei))
                    cur = p_nd
                seq.reverse()
                coords: list[list[float]] = []
                for p_nd, ei in seq:
                    e = self.edges[ei]
                    shp = list(e.get("shape") or [self.nodes[e["a"]], self.nodes[e["b"]]])
                    if self.nodes[p_nd] != shp[0] and e["b"] == p_nd:
                        shp.reverse()
                    coords.extend(shp[1:] if coords else shp)
                return round(d, 1), t1[u], coords
            if d > best.get(u, math.inf):
                continue
            for v, ei in self.forward[u]:
                if ei in closed:
                    continue
                nd = d + self.edges[ei]["min"]
                if nd < best.get(v, math.inf):
                    best[v] = nd
                    prev[v] = (u, ei)
                    heapq.heappush(pq, (nd, v))
        return None, None, []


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

    def minutes(table, node):
        value = table.get(node)
        return None if value is None else round(value, 1)

    base_rows = [
        (p["node"], p["population"] or 0, minutes(base_h, p["node"]), minutes(base_r, p["node"]))
        for p in places
    ]

    rows = []
    for c in net.data["crossings"]:
        closed = net.closed_edges([c["id"]])
        need_h = any(i in used_h for i in closed)
        need_r = any(i in used_r for i in closed)
        if not need_h and not need_r:
            lost = cut = affected = 0
        else:
            scen_h = net.times(hospitals, closed) if need_h else base_h
            scen_r = net.times(regional, closed) if need_r else base_r
            lost = cut = affected = 0
            for node, pop, a, ra in base_rows:
                b = minutes(scen_h, node) if need_h else a
                rb = minutes(scen_r, node) if need_r else ra
                disc = b is None and a is not None
                hd = None if b is None or a is None else round(b - a, 1)
                rd = None if rb is None or ra is None else round(rb - ra, 1)
                if a is not None and a <= 30 and (b is None or b > 30) and pop:
                    lost += pop
                if disc:
                    cut += pop
                if disc or (hd or 0) >= 1 or (rd or 0) >= 1:
                    affected += 1
        rows.append({k: c[k] for k in ("id", "name", "road", "lat", "lon", "length_m")} |
                    {"population_losing_access": lost,
                     "population_disconnected": cut,
                     "settlements_affected": affected})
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
