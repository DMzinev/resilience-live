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


async def _get_json_paced(http, url, params):
    """Fetch JSON from Open-Meteo with single retry on HTTP 429 and gentle spacing."""
    try:
        data = await feeds.get_json(http, url, params=params)
    except feeds.FeedError as exc:
        if "429" not in str(exc):
            raise
        await asyncio.sleep(1.0)
        data = await feeds.get_json(http, url, params=params)
    await asyncio.sleep(0.15)
    return data


async def _limits(http, lat, lon, now, ctx):
    key = f"glofas:{lat},{lon}:p{config.GLOFAS_PERCENTILE:g}"
    hit = await ctx.kv_get(key)
    if hit and time.time() - hit["at"] < 30 * 86400:
        return hit
    today = now.date()
    past = await _get_json_paced(http, URL, params={"latitude": lat, "longitude": lon, "daily": "river_discharge",
                                                   "start_date": (today - timedelta(days=5 * 365)).isoformat(),
                                                   "end_date": today.isoformat()})
    record = [v for v in (past.get("daily") or {}).get("river_discharge") or [] if isinstance(v, (int, float))]
    value = {"at": time.time(), "river": len(record) >= 365}
    if value["river"]:
        value |= {"p": percentile(record, config.GLOFAS_PERCENTILE), "max": max(record)}
    await ctx.kv_set(key, value)
    return value


async def _batch_get(http, coords, extra_params, batch_size=8):
    """Fetch Open-Meteo Flood API for batches of (lat, lon) pairs, normalizing single-dict vs list replies."""
    out = {}
    for idx in range(0, len(coords), batch_size):
        chunk = coords[idx : idx + batch_size]
        params = {
            "latitude": ",".join(str(lat) for lat, _ in chunk),
            "longitude": ",".join(str(lon) for _, lon in chunk),
            "daily": "river_discharge",
            **extra_params,
        }
        try:
            data = await _get_json_paced(http, URL, params=params)
        except Exception as exc:
            for c in chunk:
                out[c] = exc
            continue
        items = data if isinstance(data, list) else [data]
        for i, c in enumerate(chunk):
            out[c] = items[i] if i < len(items) else feeds.FeedError("incomplete batch response")
    return out


async def poll(http, net, now, ctx):
    cells = {}
    for cid, c in net.crossings.items():
        cells.setdefault((round(c["lat"], 1), round(c["lon"], 1)), []).append(cid)
    if not cells:
        return [], [], []

    now_ts = time.time()
    today = now.date()
    limits_by_cell = {}
    missing = []
    for cell in cells:
        lat, lon = cell
        key = f"glofas:{lat},{lon}:p{config.GLOFAS_PERCENTILE:g}"
        hit = await ctx.kv_get(key)
        if hit and now_ts - hit["at"] < 30 * 86400:
            limits_by_cell[cell] = hit
        else:
            missing.append(cell)

    errors = []
    hist_failed = 0
    if missing:
        past_map = await _batch_get(
            http,
            missing,
            {"start_date": (today - timedelta(days=5 * 365)).isoformat(), "end_date": today.isoformat()},
        )
        for cell in missing:
            lat, lon = cell
            res = past_map.get(cell)
            if isinstance(res, Exception):
                hist_failed += 1
                errors.append(f"{type(res).__name__}: {res}")
                continue
            record = [v for v in (res.get("daily") or {}).get("river_discharge") or [] if isinstance(v, (int, float))]
            value = {"at": now_ts, "river": len(record) >= 365}
            if value["river"]:
                value |= {"p": percentile(record, config.GLOFAS_PERCENTILE), "max": max(record)}
            await ctx.kv_set(f"glofas:{lat},{lon}:p{config.GLOFAS_PERCENTILE:g}", value)
            limits_by_cell[cell] = value

    river_cells = [c for c, lim in limits_by_cell.items() if lim.get("river")]
    signals = []
    fc_failed = 0
    if river_cells:
        fc_map = await _batch_get(http, river_cells, {"forecast_days": 10})
        for cell in river_cells:
            lat, lon = cell
            res = fc_map.get(cell)
            if isinstance(res, Exception):
                fc_failed += 1
                errors.append(f"{type(res).__name__}: {res}")
                continue
            daily = res.get("daily") or {}
            days = [
                (t, v)
                for t, v in zip(daily.get("time") or [], daily.get("river_discharge") or [])
                if isinstance(v, (int, float))
            ]
            if not days:
                continue
            day, peak = max(days, key=lambda d: d[1])
            limits = limits_by_cell[cell]
            level = "extreme" if peak > limits["max"] else "high" if peak > limits["p"] else None
            if level:
                signals.append({
                    "id": f"glofas-{lat}-{lon}-{day}",
                    "source": NAME,
                    "kind": "exposure",
                    "confidence": "modelled",
                    "crossings": cells[cell],
                    "observed_at": iso(now),
                    "valid_from": None,
                    "valid_until": None,
                    "ref": URL,
                    "note": (
                        f"GloFAS {level} river discharge forecast for {day} ({peak:.1f} m³/s, cell p"
                        f"{config.GLOFAS_PERCENTILE:g} {limits['p']:.1f}) in the nearest ~5 km river cell."
                    ),
                })

    if errors and (
        (river_cells and fc_failed >= len(river_cells))
        or (not river_cells and missing and hist_failed >= len(missing))
    ):
        raise feeds.FeedError(errors[0])
    return signals, [], errors
