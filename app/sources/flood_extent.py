"""Observed flood extent (Copernicus GFM from Sentinel-1, or a CEMS delineation) as GeoJSON from FLOOD_EXTENT_URL.

Rivers are masked as permanent water, so a crossing matches when flooding is within 300 m (M3) -> inundation.
"""
import asyncio
import hashlib
import json

from .. import config
from .. import http as feeds
from ..geo import distance_m, inside, iso

NAME = "Flood extent (GFM / CEMS)"
INTERVAL_S = 1800
MAX_STALE_S = 24 * 3600
NEAR_M = 300


class NotConfigured(Exception):
    pass


def extract_polygon_rings(geojson):
    """Validate GeoJSON size against MAX_GEOJSON_FEATURES/VERTICES and extract outer polygon rings."""
    if not isinstance(geojson, dict):
        raise feeds.FeedError("GeoJSON payload must be a JSON object.")
    features = geojson.get("features") if "features" in geojson else [geojson]
    features = features or []
    max_features = max(1, int(getattr(config, "MAX_GEOJSON_FEATURES", 5000)))
    max_vertices = max(3, int(getattr(config, "MAX_GEOJSON_VERTICES", 200000)))
    if len(features) > max_features:
        raise feeds.FeedError(f"GeoJSON exceeds max {max_features} features ({len(features)} received)")
    rings = []
    vertex_count = 0
    for f in features:
        g = (f or {}).get("geometry") or f or {}
        if g.get("type") == "Polygon":
            polys = [g["coordinates"]]
        elif g.get("type") == "MultiPolygon":
            polys = g.get("coordinates") or []
        else:
            polys = []
        for poly in polys:
            if poly and len(poly[0]) >= 3:
                vertex_count += len(poly[0])
                if vertex_count > max_vertices:
                    raise feeds.FeedError(f"GeoJSON exceeds max {max_vertices} vertices")
                rings.append([(y, x) for x, y, *_ in poly[0]])
    return rings


def signals_from(geojson, net, source, ref, now):
    rings = extract_polygon_rings(geojson)
    hit = []
    for cid, c in net.crossings.items():
        near = [r for r in rings if inside(c["lat"], c["lon"], r)
                or any(abs(a - c["lat"]) < 0.01 and abs(b - c["lon"]) < 0.014 for a, b in r)]
        if any(inside(c["lat"], c["lon"], r) or distance_m(c["lat"], c["lon"], r + r[:1]) <= NEAR_M for r in near):
            hit.append(cid)
    if not hit:
        return []
    digest = hashlib.sha1(json.dumps(geojson, sort_keys=True).encode()).hexdigest()[:10]
    return [{"id": f"flood-{digest}", "source": NAME,
             "kind": "inundation", "confidence": "observed", "crossings": hit, "observed_at": iso(now),
             "valid_from": None, "valid_until": None, "ref": ref,
             "note": f"{source}: observed flood extent within {NEAR_M} m of the crossing."}]


async def poll(http, net, now, ctx):
    urls = [u.strip() for u in (config.FLOOD_EXTENT_URL or "").split(",") if u.strip()]
    if not urls:
        raise NotConfigured("Set FLOOD_EXTENT_URL to a GFM or CEMS flood-extent GeoJSON (GFM needs a free account).")
    signals, raws, errors = [], [], []
    for url in urls:
        try:
            text = await feeds.get(http, url)
            raws.append((url, text))
            signals += await asyncio.to_thread(
                lambda u=url, t=text: signals_from(json.loads(t), net, config.FLOOD_EXTENT_SOURCE, u, now)
            )
        except Exception as e:
            errors.append(f"{url}: {e}")
    if errors and len(errors) == len(urls):
        raise feeds.FeedError("; ".join(errors[:3]))
    return signals, raws, errors
