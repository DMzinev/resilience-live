"""Build or enrich bundled road & service-tier network JSONs from a local Geofabrik OSM PBF.

Usage (requires `osmium` via `uv run --with osmium python scripts/build_from_pbf.py ...`):
  1. Enrich data/burgas_south.json with Tier 1/2/3 OSM services ONLY (preserving existing nodes/edges/crossings/places/hospitals).
  2. Build data/burgas_south_rezovo.json (unclassified+ roads, bbox extended to include Rezovo).
  3. Build data/burgas_south_4x4_tracks.json (unclassified+ plus track=10 km/h passability-weighted variant, incl. Rezovo).
  4. Build data/burgas_south_all_roads.json (all drivable roads incl. residential/service/track, incl. Rezovo).
  5. Build data/emsr738_yambol_burgas.json covering EMSR738 + Burgas, filling missing Bolyarovo village
     populations from NSI 2021 Census (bolyarovo.bg PREBROYaVANE_2021.pdf_.pdf, matched by EKATTE/name).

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

TRACK_4X4_SPEED_KMH: dict[str, int] = BASE_SPEED_KMH | {
    "track": 10,  # 4x4 / emergency off-road passability only; impassable to tourist buses & standard sedans
}

LOCAL_TRACK_SPEED_KMH: dict[str, int] = BASE_SPEED_KMH | {
    "residential": 25,
    "living_street": 15,
    "service": 20,
    "track": 15,
}

BURGAS_BBOX = (42.0, 27.35, 42.52, 28.0)
BURGAS_REZOVO_BBOX = (41.97, 27.35, 42.52, 28.05)
YAMBOL_BURGAS_BBOX = (41.90, 26.68, 42.54, 28.05)

# Official NSI 2021 Census figures for Bolyarovo Municipality (JAM03), matched from:
# https://www.bolyarovo.bg/wp-content/uploads/2025/08/PREBROYaVANE_2021.pdf_.pdf
BOLYAROVO_NSI_2021_URL = "https://www.bolyarovo.bg/wp-content/uploads/2025/08/PREBROYaVANE_2021.pdf_.pdf"
BOLYAROVO_NSI_2021: dict[str, tuple[str, int]] = {
    "болярово": ("05284", 1029),
    "bolyarovo": ("05284", 1029),
    "воден": ("11658", 273),
    "voden": ("11658", 273),
    "вълчи извор": ("12588", 25),
    "valchi izvor": ("12588", 25),
    "голямо крушево": ("15881", 149),
    "golyamo krushevo": ("15881", 149),
    "горска поляна": ("17097", 50),
    "gorska polyana": ("17097", 50),
    "денница": ("20657", 35),
    "denitsa": ("20657", 35),
    "дъбово": ("24356", 19),
    "dabovo": ("24356", 19),
    "златиница": ("31019", 19),
    "zlatinitsa": ("31019", 19),
    "иглика": ("32264", 10),
    "iglika": ("32264", 10),
    "камен връх": ("35756", 24),
    "kamen vrah": ("35756", 24),
    "крайново": ("39356", 21),
    "kraynovo": ("39356", 21),
    "малко шарково": ("46704", 190),
    "malko sharkovo": ("46704", 190),
    "мамарчево": ("46958", 325),
    "mamarchevo": ("46958", 325),
    "оман": ("53504", 54),
    "oman": ("53504", 54),
    "попово": ("57652", 229),
    "popovo": ("57652", 229),
    "ружица": ("63272", 92),
    "ruzhitsa": ("63272", 92),
    "ситово": ("66679", 70),
    "sitovo": ("66679", 70),
    "стефан караджово": ("69208", 410),
    "stefan karadzhovo": ("69208", 410),
    "странджа": ("69674", 17),
    "strandzha": ("69674", 17),
    "шарково": ("83051", 77),
    "sharkovo": ("83051", 77),
}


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
                    "name_bg": tags.get("name:bg") or tags.get("name") or "",
                    "kind": tags["place"],
                    "population": int(pop) if str(pop).isdigit() else None,
                    "population_source": "OSM population tag" if str(pop).isdigit() else None,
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


def _apply_nsi_2021_bolyarovo(place: dict[str, Any]) -> dict[str, Any]:
    """Fill missing OSM population for Bolyarovo municipality settlements from official NSI 2021 census."""
    out = dict(place)
    bg_key = str(out.pop("name_bg", "")).strip().lower()
    en_key = str(out.get("name") or "").strip().lower()
    # Restrict match to Bolyarovo municipality footprint (41.95..42.26 N, 26.70..27.08 E) to prevent name collisions
    if out["population"] is None and 41.95 <= out["lat"] <= 42.26 and 26.70 <= out["lon"] <= 27.08:
        hit = BOLYAROVO_NSI_2021.get(bg_key) or BOLYAROVO_NSI_2021.get(en_key)
        if hit:
            ekatte, pop = hit
            out["population"] = pop
            out["population_source"] = f"NSI 2021 Census (EKATTE {ekatte}, {BOLYAROVO_NSI_2021_URL})"
    return out


def build_network_dict(
    extracted: dict[str, Any],
    bbox: tuple[float, float, float, float],
    speeds_kmh: dict[str, int],
    region: str,
    *,
    apply_nsi_bolyarovo: bool = False,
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
    classified_nodes = {
        idx for e in edges if e.get("highway") in BASE_SPEED_KMH for idx in (e["a"], e["b"])
    } & set(main)
    snap_pool = classified_nodes if classified_nodes else set(main)
    main_coords = [(n_idx, nodes[n_idx][0], nodes[n_idx][1]) for n_idx in snap_pool]

    def snap(lat: float, lon: float) -> tuple[int, float]:
        best_idx = min(main_coords, key=lambda item: (item[1] - lat) ** 2 + ((item[2] - lon) * 0.743) ** 2)[0]
        return best_idx, round(km((lat, lon), nodes[best_idx]), 3)

    places = []
    for p in extracted["places"]:
        if s <= p["lat"] <= n and w <= p["lon"] <= e:
            row = _apply_nsi_2021_bolyarovo(p) if apply_nsi_bolyarovo else {k: v for k, v in p.items() if k != "name_bg"}
            nd, d = snap(row["lat"], row["lon"])
            places.append(row | {"node": nd, "snap_km": d})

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
    extracted = extract_bbox_from_pbf(
        args.pbf,
        [BURGAS_REZOVO_BBOX, YAMBOL_BURGAS_BBOX],
        set(LOCAL_TRACK_SPEED_KMH.keys()),
    )
    print(f"Extracted in {time.monotonic() - t0:.2f}s: {len(extracted['ways'])} ways, {len(extracted['places'])} places")

    n_svc = enrich_existing_services(args.data_dir / "burgas_south.json", extracted)
    print(f"Enriched data/burgas_south.json with {n_svc} services.")

    specs = [
        ("burgas_south_rezovo.json", BURGAS_REZOVO_BBOX, BASE_SPEED_KMH,
         "Burgas south coast incl. Rezovo (unclassified+ standard-vehicle roads)", False),
        ("burgas_south_4x4_tracks.json", BURGAS_REZOVO_BBOX, TRACK_4X4_SPEED_KMH,
         "Burgas south coast incl. Rezovo (unclassified+ plus 4x4 tracks at 10 km/h)", False),
        ("burgas_south_all_roads.json", BURGAS_REZOVO_BBOX, LOCAL_TRACK_SPEED_KMH,
         "Burgas south coast incl. Rezovo (all drivable roads incl. residential/service/track)", False),
        ("emsr738_yambol_burgas.json", YAMBOL_BURGAS_BBOX, BASE_SPEED_KMH,
         "Yambol-Bolyarovo-Burgas southeast corridor, Bulgaria (EMSR738 + NSI 2021 Bolyarovo populations)", True),
    ]
    for fname, bbox, speeds, region, use_nsi in specs:
        net = build_network_dict(extracted, bbox, speeds, region, apply_nsi_bolyarovo=use_nsi)
        out = args.data_dir / fname
        out.write_text(json.dumps(net, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"Wrote {out} ({out.stat().st_size / 1e6:.2f} MB): {len(net['nodes'])} nodes, {len(net['edges'])} edges, {len(net['places'])} places")


if __name__ == "__main__":
    main()
