"""Observed flood extent (Copernicus GFM from Sentinel-1, or a CEMS delineation) as GeoJSON from FLOOD_EXTENT_URL.

Rivers are masked as permanent water, so a crossing matches when flooding is within 300 m (M3) -> inundation.
"""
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


def signals_from(geojson, net, source, ref, now):
    rings = []
    for f in geojson.get("features") or [geojson]:
        g = f.get("geometry") or f
        if g.get("type") == "Polygon":
            polys = [g["coordinates"]]
        elif g.get("type") == "MultiPolygon":
            polys = g.get("coordinates") or []
        else:
            polys = []
        rings += [[(y, x) for x, y, *_ in poly[0]] for poly in polys if poly and len(poly[0]) >= 3]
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
    if not config.FLOOD_EXTENT_URL:
        raise NotConfigured("Set FLOOD_EXTENT_URL to a GFM or CEMS flood-extent GeoJSON (GFM needs a free account).")
    text = await feeds.get(http, config.FLOOD_EXTENT_URL)
    return signals_from(json.loads(text), net, config.FLOOD_EXTENT_SOURCE, config.FLOOD_EXTENT_URL, now), \
        [(config.FLOOD_EXTENT_URL, text)], []
