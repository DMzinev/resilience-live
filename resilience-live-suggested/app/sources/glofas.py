"""GloFAS river discharge forecast via Open-Meteo Flood API (Copernicus CEMS model output, ~5 km cells).

Weak for small torrents (assumption W2). A cell is flagged when its 10-day forecast peak exceeds the cell's own
5-year percentile (GLOFAS_PERCENTILE, default 99) -> exposure, suspected only (F4).
"""
import asyncio
import time
from datetime import timedelta

from .. import config
from .. import http as feeds
from ..geo import iso, percentile

NAME = "GloFAS"
INTERVAL_S = 6 * 3600
MAX_STALE_S = 36 * 3600
URL = "https://flood-api.open-meteo.com/v1/flood"


async def _limits(http, lat, lon, now, ctx):
    key = f"glofas:{lat},{lon}:p{config.GLOFAS_PERCENTILE:g}"
    hit = await ctx.kv_get(key)
    if hit and time.time() - hit["at"] < 30 * 86400:
        return hit
    today = now.date()
    past = await feeds.get_json(http, URL, params={"latitude": lat, "longitude": lon, "daily": "river_discharge",
                                                   "start_date": (today - timedelta(days=5 * 365)).isoformat(),
                                                   "end_date": today.isoformat()})
    record = [v for v in (past.get("daily") or {}).get("river_discharge") or [] if isinstance(v, (int, float))]
    value = {"at": time.time(), "river": len(record) >= 365}
    if value["river"]:
        value |= {"p": percentile(record, config.GLOFAS_PERCENTILE), "max": max(record)}
    await ctx.kv_set(key, value)
    return value


async def poll(http, net, now, ctx):
    cells = {}
    for cid, c in net.crossings.items():
        cells.setdefault((round(c["lat"], 1), round(c["lon"], 1)), []).append(cid)
    gate = asyncio.Semaphore(2)  # Open-Meteo returns HTTP 429 with more parallel requests

    async def check(cell, ids):
        lat, lon = cell
        async with gate:
            limits = await _limits(http, lat, lon, now, ctx)
            if not limits["river"]:
                return None
            daily = (await feeds.get_json(http, URL, params={"latitude": lat, "longitude": lon,
                                                             "daily": "river_discharge", "forecast_days": 10})).get("daily") or {}
        days = [(t, v) for t, v in zip(daily.get("time") or [], daily.get("river_discharge") or []) if isinstance(v, (int, float))]
        if not days:
            return None
        day, peak = max(days, key=lambda d: d[1])
        level = "extreme" if peak > limits["max"] else "high" if peak > limits["p"] else None
        if level:
            return {"id": f"glofas-{lat}-{lon}-{day}", "source": NAME, "kind": "exposure", "confidence": "modelled",
                    "crossings": ids, "observed_at": iso(now), "valid_from": None, "valid_until": None, "ref": URL,
                    "note": f"GloFAS {level} river discharge forecast for {day} ({peak:.1f} m³/s, cell p"
                            f"{config.GLOFAS_PERCENTILE:g} {limits['p']:.1f}) in the nearest ~5 km river cell."}

    results = await asyncio.gather(*(check(k, v) for k, v in cells.items()), return_exceptions=True)
    errors = [f"{type(r).__name__}: {r}" for r in results if isinstance(r, Exception)]
    if errors and len(errors) == len(results):
        raise feeds.FeedError(errors[0])
    return [r for r in results if isinstance(r, dict)], [], errors
