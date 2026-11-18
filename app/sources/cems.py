"""Copernicus Emergency Management Service, Rapid Mapping: open activations in Bulgaria.

An area of interest is a requested area, not flooded ground (assumption W1): suspected only (F4).
"""
import json

from .. import assumptions, http as feeds
from ..geo import inside, iso, wkt_rings

NAME = "Copernicus EMS"
INTERVAL_S = 1800
MAX_STALE_S = 24 * 3600
LIST = "https://rapidmapping.emergency.copernicus.eu/backend/dashboard-api/public-activations-info/"
DETAIL = "https://rapidmapping.emergency.copernicus.eu/backend/dashboard-api/public-activations/"
COUNTRY = "Bulgaria"


async def poll(http, net, now, ctx):
    text = await feeds.get(http, LIST, params={"limit": 100})
    raws, out = [(LIST, text)], []
    for item in json.loads(text).get("results") or []:
        if item.get("closed") is not False or COUNTRY not in (item.get("countries") or []):
            continue
        code = str(item["code"])
        detail = await feeds.get_json(http, DETAIL, params={"code": code})
        record = (detail.get("results") or [detail])[0]
        rings = [r for a in record.get("aois") or [] for r in wkt_rings(a.get("extent"))] or wkt_rings(record.get("extent"))
        hit = [cid for cid, c in net.crossings.items() if any(inside(c["lat"], c["lon"], r) for r in rings)]
        if hit:
            out.append({"id": f"cems-{code}", "source": NAME, "kind": "aoi", "confidence": "official", "crossings": hit,
                        "observed_at": iso(now), "valid_from": None, "valid_until": None,
                        "ref": f"https://rapidmapping.emergency.copernicus.eu/{code}",
                        "note": f"{code} ({item.get('category', 'event')}): crossing inside the official area of interest. "
                                f"{assumptions.CEMS_ATTRIBUTION}."})
    return out, raws, []
