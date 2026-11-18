"""Copernicus flood-hazard layer for the Gabrovo area (scenario input for the hybrid-F prioritisation).

Source: European river flood hazard maps (Copernicus Emergency Management Service, EFAS / JRC), return period
100 years, 100 m resolution, water depth in metres (ETRS89-LAEA, EPSG:3035). Open data, CC BY 4.0:
https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/FLOODS/EuropeanMaps/

There is NO Copernicus Rapid Mapping activation for the Gabrovo area, so no observed flood extent exists. This script
turns the modelled hazard map into a scenario "what if the 1-in-100-year flood happens" and labels it as
*Modelled / scenario*, never as an observation.

Usage:
    # download once (170 MB zip) and unzip next to the OSM file, e.g. into ../.cache/jrc/
    curl -L -o floodMap_RP100.zip https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/FLOODS/EuropeanMaps/floodMap_RP100.zip
    unzip floodMap_RP100.zip -d ../.cache/jrc
    python scripts/build_gabrovo_flood.py ../.cache/jrc/floodmap_EFAS_RP100_C.tif

Output: data/replay/gabrovo_flood_rp100.json (same envelope as data/replay/emsr738_fire.json), geometry split in
three depth bands (depth_class: shallow 0.1-0.5 m, moderate 0.5-1.5 m, deep > 1.5 m).
"""
from __future__ import annotations

import argparse
import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import shapes
from rasterio.warp import transform_bounds, transform_geom
from rasterio.windows import from_bounds
from shapely.geometry import mapping, shape

# Same bbox as scripts/build_gabrovo.py (south, west, north, east)
GABROVO_BBOX = (42.62, 25.00, 43.10, 25.65)
MIN_DEPTH_M = 0.1
BANDS = (("shallow", 0.1, 0.5), ("moderate", 0.5, 1.5), ("deep", 1.5, 1e9))
SIMPLIFY_DEG = 0.00005          # about 5 m
MIN_AREA_M2 = 2000.0            # drop slivers smaller than 2000 m2 (about 0.2 ha)
ATTRIBUTION = "© European Union, Copernicus Emergency Management Service (EFAS river flood hazard maps, JRC), CC BY 4.0"
GLOFAS_URL = ("https://flood-api.open-meteo.com/v1/flood?latitude={lat}&longitude={lon}"
              "&daily=river_discharge,river_discharge_max&past_days=7&forecast_days=7")


def glofas_context(lat: float, lon: float) -> dict | None:
    """Current GloFAS discharge for the Yantra grid cell (Observed/Modelled; optional, offline tolerated)."""
    try:
        with urllib.request.urlopen(GLOFAS_URL.format(lat=lat, lon=lon), timeout=30) as resp:
            daily = json.load(resp)["daily"]
    except Exception:
        return None
    discharge = [v for v in daily.get("river_discharge_max", []) if v is not None]
    return {
        "source": "GloFAS via Open-Meteo flood API (Copernicus EMS)",
        "point": [lat, lon],
        "days": daily.get("time"),
        "river_discharge_max_m3s": daily.get("river_discharge_max"),
        "peak_m3s": max(discharge) if discharge else None,
        "note": "Context only: a small headwater cell. It is not used to trigger or size the scenario.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tif", type=Path, help="floodmap_EFAS_RP100_C.tif")
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent.parent / "data" / "replay" / "gabrovo_flood_rp100.json")
    parser.add_argument("--no-glofas", action="store_true")
    args = parser.parse_args()

    s, w, n, e = GABROVO_BBOX
    with rasterio.open(args.tif) as src:
        left, bottom, right, top = transform_bounds("EPSG:4326", src.crs, w, s, e, n)
        window = from_bounds(left, bottom, right, top, src.transform).round_offsets().round_lengths()
        depth = src.read(1, window=window, masked=True).filled(0.0).astype("float32")
        transform = src.window_transform(window)
        crs = src.crs
    depth = np.where(np.isfinite(depth) & (depth >= MIN_DEPTH_M), depth, 0.0)
    wet_cells = int((depth > 0).sum())
    print(f"Window {depth.shape}, wet cells (>= {MIN_DEPTH_M} m): {wet_cells}, max depth {depth.max():.1f} m")

    features = []
    total_ha = 0.0
    for name, lo, hi in BANDS:
        mask = ((depth >= lo) & (depth < hi)).astype("uint8")
        if not mask.any():
            continue
        for geom, value in shapes(mask, mask=mask.astype(bool), transform=transform):
            if value != 1:
                continue
            area_m2 = shape(geom).area           # EPSG:3035 is equal-area, so this is metres squared
            if area_m2 < MIN_AREA_M2:
                continue
            ll = shape(transform_geom(crs, "EPSG:4326", geom)).simplify(SIMPLIFY_DEG, preserve_topology=True)
            if ll.is_empty:
                continue
            ha = area_m2 / 10000.0
            total_ha += ha
            features.append({"type": "Feature",
                             "properties": {"depth_class": name, "depth_min_m": lo, "depth_max_m": None if hi > 1e6 else hi,
                                            "area_ha": round(ha, 1)},
                             "geometry": mapping(ll)})
    print(f"{len(features)} polygons, {total_ha:.0f} ha in total")

    payload = {
        "event_id": "EFAS-RP100-GABROVO",
        "name": "Scenario: 1-in-100-year river flood, Gabrovo area (Yantra valley)",
        "aoi": "Gabrovo, Tryavna, Dryanovo, Sevlievo",
        "observed_at": None,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": f"Copernicus EMS / JRC European river flood hazard map, return period 100 y ({ATTRIBUTION})",
        "ref": "https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/FLOODS/EuropeanMaps/",
        "confidence": "modelled",
        "label": "Modelled scenario - NOT an observed flood extent. No CEMS Rapid Mapping activation exists for this area.",
        "return_period_years": 100,
        "buffer_m": 25.0,
        "duration_hours": 72.0,
        "p10_hours": 24.0,
        "p90_hours": 192.0,
        "duration_source": "Assumed (borrowed from the EMSR738 monitoring sequence); no observed flood duration exists for a scenario.",
        "notes": [
            "100 m resolution hazard map: narrow streets and culverts are not resolved; local depth may differ strongly.",
            "Depth bands are used only to scale the repair-cost assumption (see scripts/repair_priority.py).",
        ],
        "glofas_context": None if args.no_glofas else glofas_context(42.875, 25.325),
        "geometry": {"type": "FeatureCollection", "name": "efas_rp100_gabrovo", "features": features},
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote {args.out} ({args.out.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
