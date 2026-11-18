"""Build the Gabrovo pilot network (data/gabrovo.json) from a local Geofabrik OSM PBF.

Region: Gabrovo, Tryavna, Dryanovo and Sevlievo area (Central Balkan, Yantra river valley).
Schema: identical to the Burgas extracts (`resilience-network-v1`), so the existing engine, cost model
and console can load it unchanged (`GET /v1/network?region=gabrovo`).

Usage (needs `osmium`; see scripts/requirements-gabrovo.txt):

    python scripts/build_gabrovo.py ../.cache/bulgaria-latest.osm.pbf
    # download once with:
    #   curl -L -o bulgaria-latest.osm.pbf https://download.geofabrik.de/europe/bulgaria-latest.osm.pbf

Road classes: unclassified and above (as in the Burgas extract) plus residential and living_street,
because Gabrovo is a dense linear city in a valley and local streets carry real alternative routes.
Service roads and tracks are left out on purpose (documented limitation).

Data (c) OpenStreetMap contributors (ODbL), extracted from Geofabrik bulgaria-latest.osm.pbf.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_from_pbf as base  # noqa: E402  (re-use the Burgas extractor and graph builder)

# south, west, north, east
GABROVO_BBOX = (42.62, 25.00, 43.10, 25.65)
REGION_NAME = "Gabrovo area: Gabrovo, Tryavna, Dryanovo and Sevlievo (Central Balkan, Yantra valley), Bulgaria"

GABROVO_SPEED_KMH: dict[str, int] = base.BASE_SPEED_KMH | {
    "residential": 25,
    "living_street": 15,
}

# Name used by network.Network.regional (the regional reference hospital for the "regional" access metric).
REGIONAL_HOSPITAL_HINT = ("Габрово", "Gabrovo")


HOSPITAL_NAME_BLOCKLIST = ("землянка", "partisan")
WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"
WIKIDATA_UA = "resilience-live-gabrovo/1.0 (CASSINI hackathon research script)"
MATCH_RADIUS_KM = 1.5


def fetch_wikidata_population(bbox: tuple[float, float, float, float]) -> list[dict]:
    """Latest population statement per Wikidata settlement in the bbox (labels in Bulgarian).

    Wikidata mirrors the NSI/GRAO figures; every value is stored with its reference date and labelled
    "Observed (third-party, unverified)" so the team can replace it by an official NSI 2021 table later.
    """
    s, w, n, e = bbox
    query = f"""
    SELECT ?item ?itemLabel ?loc ?pop ?time WHERE {{
      SERVICE wikibase:box {{ ?item wdt:P625 ?loc .
        bd:serviceParam wikibase:cornerSouthWest "Point({w} {s})"^^geo:wktLiteral .
        bd:serviceParam wikibase:cornerNorthEast "Point({e} {n})"^^geo:wktLiteral . }}
      ?item p:P1082 ?st . ?st ps:P1082 ?pop . ?st pq:P585 ?time .
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "bg,en". }}
    }}"""
    url = WIKIDATA_SPARQL + "?" + urllib.parse.urlencode({"query": query})
    req = urllib.request.Request(url, headers={"Accept": "application/sparql-results+json", "User-Agent": WIKIDATA_UA})
    with urllib.request.urlopen(req, timeout=120) as resp:
        rows = json.load(resp)["results"]["bindings"]
    best: dict[str, dict] = {}
    for r in rows:
        match = r["loc"]["value"].replace("Point(", "").replace(")", "").split()
        qid = r["item"]["value"].rsplit("/", 1)[-1]
        day = r["time"]["value"][:10]
        if qid not in best or day > best[qid]["date"]:
            best[qid] = {"qid": qid, "label": r["itemLabel"]["value"], "lat": float(match[1]), "lon": float(match[0]),
                         "population": int(float(r["pop"]["value"])), "date": day}
    return list(best.values())


def enrich_population(places: list[dict], records: list[dict]) -> int:
    """Fill missing OSM populations from Wikidata when the Bulgarian name matches within MATCH_RADIUS_KM."""
    filled = 0
    for p in places:
        if p.get("population"):
            continue
        name = (p.get("name_bg") or p.get("name") or "").strip().lower()
        best, best_d = None, MATCH_RADIUS_KM
        for r in records:
            if r["label"].strip().lower() != name:
                continue
            d = base.km((p["lat"], p["lon"]), (r["lat"], r["lon"]))
            if d <= best_d:
                best, best_d = r, d
        if best:
            p["population"] = best["population"]
            p["population_source"] = f"Wikidata {best['qid']} (population as of {best['date']}; unverified against NSI 2021)"
            filled += 1
    return filled


def pick_regional_hospital(hospitals: list[dict]) -> str | None:
    """The largest-looking hospital in Gabrovo town: prefer names containing 'МБАЛ'/'УМБАЛ' and 'Габрово'."""
    scored = []
    for h in hospitals:
        name = h.get("name") or ""
        score = 0
        if "МБАЛ" in name or "MBAL" in name.upper():
            score += 2
        if any(hint.lower() in name.lower() for hint in REGIONAL_HOSPITAL_HINT):
            score += 1
        scored.append((score, name))
    scored.sort(reverse=True)
    return scored[0][1] if scored and scored[0][0] >= 2 else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pbf", type=Path, help="Path to bulgaria-latest.osm.pbf")
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parent.parent / "data")
    parser.add_argument("--no-wikidata", action="store_true", help="skip the Wikidata population enrichment (offline)")
    args = parser.parse_args()

    t0 = time.monotonic()
    extracted = base.extract_bbox_from_pbf(args.pbf, [GABROVO_BBOX], set(GABROVO_SPEED_KMH))
    print(f"Extracted in {time.monotonic() - t0:.1f}s: {len(extracted['ways'])} ways, "
          f"{len(extracted['places'])} places, {len(extracted['hospitals'])} hospitals")

    if not args.no_wikidata:
        try:
            records = fetch_wikidata_population(GABROVO_BBOX)
            print(f"Wikidata: {len(records)} settlements with a population statement; "
                  f"filled {enrich_population(extracted['places'], records)} OSM places")
        except Exception as err:  # offline or endpoint down: keep going, report honestly
            print(f"WARNING: Wikidata enrichment skipped ({err})")

    net = base.build_network_dict(extracted, GABROVO_BBOX, GABROVO_SPEED_KMH, REGION_NAME)
    # drop memorials mapped as hospitals (e.g. a partisan medical dugout) - they are not care facilities
    net["hospitals"] = [h for h in net["hospitals"] if not any(w in (h["name"] or "").lower() for w in HOSPITAL_NAME_BLOCKLIST)]
    regional = pick_regional_hospital(net["hospitals"])
    if regional:
        net["regional_hospital"] = regional
    unpopulated = [p["name"] for p in net["places"] if not p.get("population")]
    net["notes"] = [
        "Population: OSM place population=* tag, otherwise the latest Wikidata statement matched by Bulgarian name "
        "within 1.5 km (see population_source per place). Places left without a value count as 0 people.",
        "Roads: unclassified and above plus residential and living_street. Service roads and tracks are not modelled.",
    ]
    net["unpopulated_places"] = unpopulated

    out = args.data_dir / "gabrovo.json"
    out.write_text(json.dumps(net, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote {out} ({out.stat().st_size / 1e6:.2f} MB): {len(net['nodes'])} nodes, {len(net['edges'])} edges, "
          f"{len(net['crossings'])} crossings, {len(net['places'])} places "
          f"({len(unpopulated)} without population), {len(net['hospitals'])} hospitals, {len(net['services'])} services")
    print(f"Regional hospital: {regional or '(none matched)'}")


if __name__ == "__main__":
    main()
