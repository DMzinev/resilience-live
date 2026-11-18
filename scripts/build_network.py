"""Build or enrich bundled OpenStreetMap road & service-tier network extracts.

Data (c) OpenStreetMap contributors (ODbL), via Overpass API.
Supports Tier 1 (life_critical), Tier 2 (essential), and Tier 3 (community) facilities.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import Any

import httpx

SPEED_KMH: dict[str, int] = {
    "motorway": 100,
    "trunk": 80,
    "primary": 70,
    "secondary": 60,
    "tertiary": 50,
    "unclassified": 40,
    "motorway_link": 50,
    "trunk_link": 50,
    "primary_link": 40,
    "secondary_link": 40,
    "tertiary_link": 30,
}

DEFAULT_BBOX = (42.0, 27.35, 42.52, 28.0)
YAMBOL_BURGAS_BBOX = (41.93, 26.72, 42.52, 28.0)
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
HEADERS = {"User-Agent": "ResilienceWatch-Live/0.1 (CASSINI hackathon research prototype)", "Accept": "application/json"}


def _overpass_post(query: str, timeout: float = 90.0) -> dict[str, Any]:
    import time
    last_err: Exception | None = None
    for url in OVERPASS_URLS:
        for attempt in range(2):
            try:
                r = httpx.post(url, data={"data": query}, headers=HEADERS, timeout=timeout)
                if r.status_code in (429, 502, 503, 504):
                    time.sleep(2 * (attempt + 1))
                    continue
                r.raise_for_status()
                return r.json()
            except Exception as exc:
                last_err = exc
                time.sleep(1.5)
    raise RuntimeError(f"Overpass query failed across mirrors: {last_err}")


def km(a: tuple[float, float] | list[float], b: tuple[float, float] | list[float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1.0, h)))


def point(p: dict[str, float]) -> tuple[float, float]:
    return round(p["lat"], 6), round(p["lon"], 6)


def oneway(tags: dict[str, str]) -> int:
    value = tags.get("oneway")
    if value in ("yes", "1", "true") or tags.get("junction") == "roundabout" or tags.get("highway") == "motorway":
        return 1
    return -1 if value == "-1" else 0


def classify_service(tags: dict[str, str]) -> tuple[str, str] | None:
    amenity = tags.get("amenity", "")
    emergency = tags.get("emergency", "")
    shop = tags.get("shop", "")
    pub_tr = tags.get("public_transport", "")
    railway = tags.get("railway", "")

    if amenity in ("hospital", "clinic", "fire_station") or emergency in ("ambulance_station", "fire_station"):
        kind = emergency if emergency in ("ambulance_station", "fire_station") else amenity
        return "life_critical", kind
    if amenity in ("pharmacy", "school", "fuel") or shop == "supermarket":
        kind = "supermarket" if shop == "supermarket" else amenity
        return "essential", kind
    if amenity in ("bank", "post_office", "townhall") or pub_tr == "station" or railway == "station":
        kind = amenity or pub_tr or "station"
        return "community", kind
    return None


def largest_component(count: int, edges: list[dict[str, Any]]) -> list[int]:
    parent = list(range(count))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for e in edges:
        parent[find(e["a"])] = find(e["b"])
    groups: dict[int, list[int]] = {}
    for n in range(count):
        groups.setdefault(find(n), []).append(n)
    return max(groups.values(), key=len)


def crossings(nodes: list[list[float]], edges: list[dict[str, Any]], places: list[dict[str, Any]]) -> list[dict[str, Any]]:
    bridge = [i for i, e in enumerate(edges) if e["bridge"]]
    groups: list[list[int]] = []
    for i in bridge:
        mid = nodes[edges[i]["a"]]
        for group in groups:
            if edges[group[0]]["road"] == edges[i]["road"] and km(mid, nodes[edges[group[0]]["a"]]) < 0.15:
                group.append(i)
                break
        else:
            groups.append([i])
    result = []
    for n, group in enumerate(groups, 1):
        lat = sum(nodes[edges[i]["a"]][0] for i in group) / len(group)
        lon = sum(nodes[edges[i]["a"]][1] for i in group) / len(group)
        near = min(places, key=lambda p: km((lat, lon), (p["lat"], p["lon"]))) if places else {"name": "area"}
        road = edges[group[0]]["road"]
        label = f"Road {road}" if road.replace("-", "").isdigit() else road.replace("_", " ").title()
        result.append({
            "id": f"X{n:03d}",
            "name": f"{label} bridge near {near['name']}",
            "road": road,
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "edges": group,
            "length_m": round(sum(edges[i]["km"] for i in group) / len(group) * 1000),
        })
    return result


def _elem_lat_lon(e: dict[str, Any]) -> tuple[float | None, float | None]:
    lat = e.get("lat", (e.get("center") or {}).get("lat"))
    lon = e.get("lon", (e.get("center") or {}).get("lon"))
    if lat is None and e.get("bounds"):
        b = e["bounds"]
        lat, lon = (b["minlat"] + b["maxlat"]) / 2, (b["minlon"] + b["maxlon"]) / 2
    return lat, lon


def build(raw: dict[str, Any], bbox: tuple[float, float, float, float], region: str) -> dict[str, Any]:
    ways = [
        e for e in raw["elements"]
        if e["type"] == "way" and e.get("tags", {}).get("highway") in SPEED_KMH and len(e.get("geometry") or []) >= 2
    ]
    uses: dict[tuple[float, float], int] = {}
    for way in ways:
        pts = [point(p) for p in way["geometry"]]
        for i, p in enumerate(pts):
            uses[p] = uses.get(p, 0) + (2 if i in (0, len(pts) - 1) else 1)

    index: dict[tuple[float, float], int] = {}
    nodes: list[list[float]] = []
    edges: list[dict[str, Any]] = []

    def node(p: tuple[float, float]) -> int:
        if p not in index:
            index[p] = len(nodes)
            nodes.append(list(p))
        return index[p]

    for way in ways:
        tags = way["tags"]
        pts = [point(p) for p in way["geometry"]]
        speed, direction = SPEED_KMH[tags["highway"]], oneway(tags)
        if direction == -1:
            pts.reverse()
        start, length, shape = 0, 0.0, [pts[0]]
        for i in range(1, len(pts)):
            length += km(pts[i - 1], pts[i])
            shape.append(pts[i])
            if uses[pts[i]] > 1 or i == len(pts) - 1:
                edges.append({
                    "a": node(pts[start]),
                    "b": node(pts[i]),
                    "km": round(length, 4),
                    "min": round(length / speed * 60, 3),
                    "oneway": bool(direction),
                    "way": way["id"],
                    "road": tags.get("ref") or tags.get("name") or tags["highway"],
                    "bridge": tags.get("bridge") not in (None, "no"),
                    "shape": [[round(y, 5), round(x, 5)] for y, x in shape],
                })
                start, length, shape = i, 0.0, [pts[i]]

    main = largest_component(len(nodes), edges)

    def snap(lat: float, lon: float) -> tuple[int, float]:
        best = min(main, key=lambda n: km((lat, lon), nodes[n]))
        return best, round(km((lat, lon), nodes[best]), 3)

    places, hospitals, services = [], [], []
    for e in raw["elements"]:
        tags = e.get("tags", {})
        lat, lon = _elem_lat_lon(e)
        if lat is None or lon is None:
            continue
        if tags.get("place") in ("city", "town", "village"):
            n, d = snap(lat, lon)
            population = tags.get("population", "")
            places.append({
                "name": tags.get("name:en") or tags.get("name"),
                "kind": tags["place"],
                "population": int(population) if str(population).isdigit() else None,
                "lat": round(lat, 5),
                "lon": round(lon, 5),
                "node": n,
                "snap_km": d,
            })
        if tags.get("amenity") == "hospital":
            n, d = snap(lat, lon)
            hospitals.append({
                "name": tags.get("name:en") or tags.get("name") or "Unnamed (mapped as hospital)",
                "lat": round(lat, 5),
                "lon": round(lon, 5),
                "node": n,
                "snap_km": d,
            })
        svc_cls = classify_service(tags)
        if svc_cls:
            tier, kind = svc_cls
            n, d = snap(lat, lon)
            services.append({
                "name": tags.get("name:en") or tags.get("name") or f"Unnamed ({kind})",
                "tier": tier,
                "kind": kind,
                "lat": round(lat, 5),
                "lon": round(lon, 5),
                "node": n,
                "snap_km": d,
            })

    return {
        "schema": "resilience-network-v1",
        "region": region,
        "bbox": list(bbox),
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "OpenStreetMap contributors (ODbL), via Overpass API",
        "speeds_kmh": SPEED_KMH,
        "nodes": nodes,
        "edges": edges,
        "places": places,
        "hospitals": hospitals,
        "services": services,
        "crossings": crossings(nodes, edges, places),
    }


def fetch_overpass(bbox: tuple[float, float, float, float]) -> dict[str, Any]:
    s, w, n, e = bbox
    hw = "|".join(SPEED_KMH.keys())
    q = f"""
    [out:json][timeout:60];
    (
      way["highway"~"^({hw})$"]({s},{w},{n},{e});
      nw["place"~"^(city|town|village)$"]({s},{w},{n},{e});
      nw["amenity"~"^(hospital|clinic|fire_station|pharmacy|school|fuel|bank|post_office|townhall)$"]({s},{w},{n},{e});
      nw["emergency"~"^(ambulance_station|fire_station)$"]({s},{w},{n},{e});
      nw["shop"="supermarket"]({s},{w},{n},{e});
      nw["public_transport"="station"]({s},{w},{n},{e});
    );
    out center geom qt;
    """
    return _overpass_post(q, timeout=90.0)


def enrich_services_only(existing_path: Path) -> dict[str, Any]:
    """Fetch Tier 1/2/3 services from Overpass and attach them to an existing network JSON
    without altering nodes, edges, crossings, places, or hospitals."""
    data = json.loads(existing_path.read_text(encoding="utf-8"))
    s, w, n, e = data["bbox"]
    q = f"""
    [out:json][timeout:45];
    (
      nw["amenity"~"^(hospital|clinic|fire_station|pharmacy|school|fuel|bank|post_office|townhall)$"]({s},{w},{n},{e});
      nw["emergency"~"^(ambulance_station|fire_station)$"]({s},{w},{n},{e});
      nw["shop"="supermarket"]({s},{w},{n},{e});
      nw["public_transport"="station"]({s},{w},{n},{e});
    );
    out center qt;
    """
    raw = _overpass_post(q, timeout=60.0)
    nodes = data["nodes"]
    main = largest_component(len(nodes), data["edges"])

    def snap(lat: float, lon: float) -> tuple[int, float]:
        best = min(main, key=lambda idx: km((lat, lon), nodes[idx]))
        return best, round(km((lat, lon), nodes[best]), 3)

    services = []
    seen = set()
    for elem in raw.get("elements") or []:
        tags = elem.get("tags", {})
        svc_cls = classify_service(tags)
        if not svc_cls:
            continue
        lat, lon = _elem_lat_lon(elem)
        if lat is None or lon is None:
            continue
        tier, kind = svc_cls
        name = tags.get("name:en") or tags.get("name") or f"Unnamed ({kind})"
        key = (tier, kind, name, round(lat, 4), round(lon, 4))
        if key in seen:
            continue
        seen.add(key)
        node_idx, dist_km = snap(lat, lon)
        services.append({
            "name": name,
            "tier": tier,
            "kind": kind,
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "node": node_idx,
            "snap_km": dist_km,
        })
    data["services"] = services
    existing_path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--enrich-services", type=Path, help="Add Tier 1-3 services to an existing network JSON")
    parser.add_argument("--bbox", nargs=4, type=float, metavar=("S", "W", "N", "E"), default=YAMBOL_BURGAS_BBOX)
    parser.add_argument("--region", default="Yambol-Burgas southeast corridor, Bulgaria (Elhovo, Bolyarovo, Sredets, Burgas, Tsarevo)")
    parser.add_argument("--output", type=Path, help="Output path for a freshly built network JSON")
    args = parser.parse_args()

    if args.enrich_services:
        d = enrich_services_only(args.enrich_services)
        print(f"Enriched {args.enrich_services} with {len(d['services'])} services.")
    elif args.output:
        raw = fetch_overpass(tuple(args.bbox))
        net = build(raw, tuple(args.bbox), args.region)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(net, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(
            f"{len(net['nodes'])} nodes, {len(net['edges'])} edges, {len(net['crossings'])} crossings, "
            f"{len(net['places'])} settlements, {len(net['services'])} services -> {args.output}"
        )


if __name__ == "__main__":
    main()
