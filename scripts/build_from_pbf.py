"""Build or enrich bundled road & service-tier network JSONs from a local Geofabrik OSM PBF.

Usage (requires `osmium` via `uv run --with osmium python scripts/build_from_pbf.py ...`):
  1. Enrich data/burgas_south.json with Tier 1/2/3 OSM services (preserving existing nodes/edges/crossings).
  2. Build data/emsr738_yambol_burgas.json covering EMSR738 (Gorska Polyana / Bolyarovo / Elhovo / Burgas).
  3. Build data/burgas_south_all_roads.json including tracks and local roads for Question 7 sensitivity.

Data (c) OpenStreetMap contributors (ODbL), extracted from Geofabrik bulgaria-latest.osm.pbf.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import osmium

BASE_SPEED_KMH: dict[str, int] = {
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

LOCAL_TRACK_SPEED_KMH: dict[str, int] = BASE_SPEED_KMH | {
    "residential": 25,
    "living_street": 15,
    "service": 20,
    "track": 15,
}

BURGAS_BBOX = (42.0, 27.35, 42.52, 28.0)
YAMBOL_BURGAS_BBOX = (41.90, 26.68, 42.54, 28.02)


def km(a: tuple[float, float] | list[float], b: tuple[float, float] | list[float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1.0, h)))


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


def compute_crossings(nodes: list[list[float]], edges: list[dict[str, Any]], places: list[dict[str, Any]]) -> list[dict[str, Any]]:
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


def extract_bbox_from_pbf(
    pbf_path: Path,
    bboxes: list[tuple[float, float, float, float]],
    allowed_highways: set[str],
) -> dict[str, Any]:
    """Single-pass extraction with C++ Entity+Key filters? No: pass 1 gets tagged items + all needed way node refs;
    wait: with_locations() in FileProcessor resolves all way node locations in C++ automatically."""
    s_min = min(b[0] for b in bboxes)
    w_min = min(b[1] for b in bboxes)
    n_max = max(b[2] for b in bboxes)
    e_max = max(b[3] for b in bboxes)

    def in_union(lat: float, lon: float) -> bool:
        return s_min <= lat <= n_max and w_min <= lon <= e_max

    ways: list[dict[str, Any]] = []
    places: list[dict[str, Any]] = []
    services: list[dict[str, Any]] = []
    hospitals: list[dict[str, Any]] = []

    fp = (
        osmium.FileProcessor(str(pbf_path))
        .with_locations()
        .with_filter(osmium.filter.KeyFilter("highway", "place", "amenity", "emergency", "shop", "public_transport", "railway"))
    )
    for obj in fp:
        tags = {t.k: t.v for t in obj.tags}
        if obj.is_node():
            if not obj.location.valid():
                continue
            lat, lon = obj.location.lat, obj.location.lon
            if not in_union(lat, lon):
                continue
            if tags.get("place") in ("city", "town", "village"):
                pop = tags.get("population", "")
                places.append({
                    "name": tags.get("name:en") or tags.get("name") or "Unnamed",
                    "kind": tags["place"],
                    "population": int(pop) if str(pop).isdigit() else None,
                    "lat": round(lat, 5),
                    "lon": round(lon, 5),
                })
            if tags.get("amenity") == "hospital":
                hospitals.append({
                    "name": tags.get("name:en") or tags.get("name") or "Unnamed (mapped as hospital)",
                    "lat": round(lat, 5),
                    "lon": round(lon, 5),
                })
            svc = classify_service(tags)
            if svc:
                tier, kind = svc
                services.append({
                    "name": tags.get("name:en") or tags.get("name") or f"Unnamed ({kind})",
                    "tier": tier,
                    "kind": kind,
                    "lat": round(lat, 5),
                    "lon": round(lon, 5),
                })
        elif obj.is_way():
            hw = tags.get("highway")
            if hw in allowed_highways and len(obj.nodes) >= 2:
                pts = []
                any_in = False
                for nd in obj.nodes:
                    if nd.location.valid():
                        lat, lon = round(nd.location.lat, 6), round(nd.location.lon, 6)
                        pts.append((lat, lon))
                        if in_union(lat, lon):
                            any_in = True
                if any_in and len(pts) >= 2:
                    ways.append({"id": obj.id, "tags": tags, "pts": pts})
            else:
                # Way-mapped facility or place centroid
                svc = classify_service(tags)
                if svc or tags.get("amenity") == "hospital":
                    valid_pts = [(nd.location.lat, nd.location.lon) for nd in obj.nodes if nd.location.valid()]
                    if valid_pts:
                        lat = sum(p[0] for p in valid_pts) / len(valid_pts)
                        lon = sum(p[1] for p in valid_pts) / len(valid_pts)
                        if in_union(lat, lon):
                            if tags.get("amenity") == "hospital":
                                hospitals.append({
                                    "name": tags.get("name:en") or tags.get("name") or "Unnamed (mapped as hospital)",
                                    "lat": round(lat, 5),
                                    "lon": round(lon, 5),
                                })
                            if svc:
                                tier, kind = svc
                                services.append({
                                    "name": tags.get("name:en") or tags.get("name") or f"Unnamed ({kind})",
                                    "tier": tier,
                                    "kind": kind,
                                    "lat": round(lat, 5),
                                    "lon": round(lon, 5),
                                })
    return {"ways": ways, "places": places, "hospitals": hospitals, "services": services}


def build_network_dict(
    extracted: dict[str, Any],
    bbox: tuple[float, float, float, float],
    speeds_kmh: dict[str, int],
    region: str,
) -> dict[str, Any]:
    s, w, n, e = bbox
    ways = [
        way for way in extracted["ways"]
        if way["tags"].get("highway") in speeds_kmh
        and any(s <= lat <= n and w <= lon <= e for lat, lon in way["pts"])
    ]

    uses: dict[tuple[float, float], int] = {}
    for way in ways:
        pts = way["pts"]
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
        pts = list(way["pts"])
        hw = tags["highway"]
        speed, direction = speeds_kmh[hw], oneway(tags)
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
                    "road": tags.get("ref") or tags.get("name") or hw,
                    "highway": hw,
                    "bridge": tags.get("bridge") not in (None, "no"),
                    "shape": [[round(y, 5), round(x, 5)] for y, x in shape],
                })
                start, length, shape = i, 0.0, [pts[i]]

    main = largest_component(len(nodes), edges)
    main_coords = [(n_idx, nodes[n_idx][0], nodes[n_idx][1]) for n_idx in main]

    def snap(lat: float, lon: float) -> tuple[int, float]:
        best_idx = min(main_coords, key=lambda item: (item[1] - lat) ** 2 + ((item[2] - lon) * 0.743) ** 2)[0]
        return best_idx, round(km((lat, lon), nodes[best_idx]), 3)

    places = []
    for p in extracted["places"]:
        if s <= p["lat"] <= n and w <= p["lon"] <= e:
            nd, d = snap(p["lat"], p["lon"])
            places.append(p | {"node": nd, "snap_km": d})

    hospitals = []
    for h in extracted["hospitals"]:
        if s <= h["lat"] <= n and w <= h["lon"] <= e:
            nd, d = snap(h["lat"], h["lon"])
            hospitals.append(h | {"node": nd, "snap_km": d})

    services = []
    seen = set()
    for svc in extracted["services"]:
        if s <= svc["lat"] <= n and w <= svc["lon"] <= e:
            key = (svc["tier"], svc["kind"], svc["name"], round(svc["lat"], 4), round(svc["lon"], 4))
            if key in seen:
                continue
            seen.add(key)
            nd, d = snap(svc["lat"], svc["lon"])
            services.append(svc | {"node": nd, "snap_km": d})

    return {
        "schema": "resilience-network-v1",
        "region": region,
        "bbox": list(bbox),
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "OpenStreetMap contributors (ODbL), via Geofabrik Bulgaria PBF",
        "speeds_kmh": speeds_kmh,
        "nodes": nodes,
        "edges": edges,
        "places": places,
        "hospitals": hospitals,
        "services": services,
        "crossings": compute_crossings(nodes, edges, places),
    }


def enrich_existing_services(existing_path: Path, extracted: dict[str, Any]) -> int:
    """Attach Tier 1/2/3 OSM services onto existing burgas_south.json without altering nodes/edges/crossings/places/hospitals."""
    data = json.loads(existing_path.read_text(encoding="utf-8"))
    s, w, n, e = data["bbox"]
    nodes = data["nodes"]
    main = largest_component(len(nodes), data["edges"])
    main_coords = [(idx, nodes[idx][0], nodes[idx][1]) for idx in main]

    def snap(lat: float, lon: float) -> tuple[int, float]:
        best_idx = min(main_coords, key=lambda item: (item[1] - lat) ** 2 + ((item[2] - lon) * 0.743) ** 2)[0]
        return best_idx, round(km((lat, lon), nodes[best_idx]), 3)

    services = []
    seen = set()
    for svc in extracted["services"]:
        if s <= svc["lat"] <= n and w <= svc["lon"] <= e:
            key = (svc["tier"], svc["kind"], svc["name"], round(svc["lat"], 4), round(svc["lon"], 4))
            if key in seen:
                continue
            seen.add(key)
            nd, d = snap(svc["lat"], svc["lon"])
            services.append(svc | {"node": nd, "snap_km": d})
    data["services"] = services
    existing_path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return len(services)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pbf", type=Path, help="Path to bulgaria-latest.osm.pbf")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    args = parser.parse_args()

    t0 = time.monotonic()
    extracted = extract_bbox_from_pbf(args.pbf, [BURGAS_BBOX, YAMBOL_BURGAS_BBOX], set(LOCAL_TRACK_SPEED_KMH.keys()))
    print(
        f"Extracted in {time.monotonic() - t0:.2f}s: {len(extracted['ways'])} ways, "
        f"{len(extracted['places'])} places, {len(extracted['services'])} services"
    )

    # 1) Enrich existing data/burgas_south.json with Tier 1-3 services only
    bs_path = args.data_dir / "burgas_south.json"
    n_svc = enrich_existing_services(bs_path, extracted)
    print(f"Enriched {bs_path} with {n_svc} Tier 1/2/3 services.")

    # 2) Build EMSR738 Yambol-Burgas extract (unclassified and above)
    emsr_net = build_network_dict(
        extracted,
        YAMBOL_BURGAS_BBOX,
        BASE_SPEED_KMH,
        "Yambol-Bolyarovo-Burgas southeast corridor, Bulgaria (EMSR738 + Burgas)",
    )
    emsr_path = args.data_dir / "emsr738_yambol_burgas.json"
    emsr_path.write_text(json.dumps(emsr_net, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(
        f"Wrote {emsr_path} ({emsr_path.stat().st_size / 1e6:.2f} MB): "
        f"{len(emsr_net['nodes'])} nodes, {len(emsr_net['edges'])} edges, "
        f"{len(emsr_net['places'])} places, {len(emsr_net['services'])} services"
    )

    # 3) Build Burgas south including tracks & local roads for Question 7 sensitivity
    bs_all = build_network_dict(
        extracted,
        BURGAS_BBOX,
        LOCAL_TRACK_SPEED_KMH,
        "Burgas south coast, Bulgaria (all drivable roads incl. residential/service/track)",
    )
    bs_all_path = args.data_dir / "burgas_south_all_roads.json"
    bs_all_path.write_text(json.dumps(bs_all, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(
        f"Wrote {bs_all_path} ({bs_all_path.stat().st_size / 1e6:.2f} MB): "
        f"{len(bs_all['nodes'])} nodes, {len(bs_all['edges'])} edges, "
        f"{len(bs_all['places'])} places, {len(bs_all['services'])} services"
    )


if __name__ == "__main__":
    main()
