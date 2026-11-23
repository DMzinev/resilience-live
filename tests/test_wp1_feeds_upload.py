"""Tests for WP1 (batched GloFAS, resilient DATEX II, GeoJSON upload) and WP3 on-demand VOI."""
import asyncio
import time
from datetime import datetime, timezone

import pytest

from app import config, network, voi
from app import http as feeds
from app.sources import datex, glofas


class _MemCtx:
    def __init__(self):
        self.kv = {}

    async def kv_get(self, key):
        return self.kv.get(key)

    async def kv_set(self, key, value):
        self.kv[key] = value


def test_glofas_batches_cells_uses_cache_and_emits_signals(monkeypatch):
    net = network.load()
    cells = sorted({(round(c["lat"], 1), round(c["lon"], 1)) for c in net.crossings.values()})
    calls = []
    hist_series = [1.0] * 399 + [10.0]

    async def fake_get_json(_http, _url, params=None):
        calls.append(dict(params or {}))
        lats = str(params["latitude"]).split(",")
        is_hist = "start_date" in params
        items = []
        for idx, _ in enumerate(lats):
            if is_hist:
                # Only the first cell is a modelled river cell; remaining cells have insufficient series.
                series = hist_series if idx == 0 and len(calls) == 1 else [0.5] * 20
            else:
                series = [12.0, 2.0, 1.0]
            items.append({"daily": {"time": ["2026-11-21", "2026-11-22", "2026-11-23"][: len(series)], "river_discharge": series}})
        return items[0] if len(items) == 1 else items

    async def fast_sleep(_s):
        return None

    monkeypatch.setattr(glofas.feeds, "get_json", fake_get_json)
    monkeypatch.setattr(glofas.asyncio, "sleep", fast_sleep)

    ctx = _MemCtx()
    now = datetime(2026, 11, 21, 12, tzinfo=timezone.utc)
    sigs, _, errs = asyncio.run(glofas.poll(None, net, now, ctx))

    assert errs == []
    assert len(sigs) == 1
    assert sigs[0]["kind"] == "exposure"
    hist_calls = [c for c in calls if "start_date" in c]
    fc_calls = [c for c in calls if "forecast_days" in c]
    # Batched: much fewer history calls than raw crossing count, and forecast only ran on river cells.
    assert len(hist_calls) == max(1, (len(cells) + 7) // 8)
    assert len(fc_calls) == 1

    # Second poll skips cached 30-day history calls completely and only hits forecast.
    calls.clear()
    sigs2, _, errs2 = asyncio.run(glofas.poll(None, net, now, ctx))
    assert errs2 == [] and len(sigs2) == 1
    assert [c for c in calls if "start_date" in c] == []
    assert len([c for c in calls if "forecast_days" in c]) == 1


def test_datex_concurrent_and_cached_fallback(monkeypatch):
    net = network.load()
    now = datetime(2026, 11, 21, 12, tzinfo=timezone.utc)
    empty_xml = "<d2LogicalModel xmlns='http://datex2.eu/schema/2/2_0'></d2LogicalModel>"
    monkeypatch.setattr(datex, "_last_text", {"roadworks_r01": ("https://cached/r01.xml", empty_xml)})
    seen_attempts = []

    async def fake_get(_http, url, **kw):
        seen_attempts.append(kw.get("attempts"))
        if "roadworks_r01" in url:
            raise feeds.FeedError("TimeoutError")
        if "20261121_" in url:
            return empty_xml
        raise feeds.FeedError("HTTP 404")

    monkeypatch.setattr(datex.feeds, "get", fake_get)
    sigs, raws, errs = asyncio.run(datex.poll(None, net, now, None))
    assert sigs == []
    assert all(a == 2 for a in seen_attempts)
    # roadworks_r01 used stale cache with non-fatal warning; other 5 categories succeeded live.
    assert len(raws) == len(datex.CATEGORIES) - 1
    assert len(errs) == 1 and "roadworks_r01" in errs[0] and "cached fallback" in errs[0]


def test_datex_all_fail_without_cache_raises(monkeypatch):
    net = network.load()
    now = datetime(2026, 11, 21, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(datex, "_last_text", {})

    async def fail_get(_http, _url, **_kw):
        raise feeds.FeedError("HTTP 503")

    monkeypatch.setattr(datex.feeds, "get", fail_get)
    with pytest.raises(feeds.FeedError):
        asyncio.run(datex.poll(None, net, now, None))


def test_hazards_upload_intersects_crossing_and_enforces_limits(client, monkeypatch):
    net = network.load()
    c = net.crossings["X027"]
    lat, lon = c["lat"], c["lon"]
    box = [[lon - 0.004, lat - 0.004], [lon + 0.004, lat - 0.004], [lon + 0.004, lat + 0.004], [lon - 0.004, lat + 0.004], [lon - 0.004, lat - 0.004]]
    payload = {
        "region": "burgas_south",
        "hours": 24,
        "geojson": {
            "type": "FeatureCollection",
            "features": [{"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [box]}}],
        },
    }
    resp = client.post("/v1/hazards/upload", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["hazard"] == "flood"
    assert len(body["map_overlay"]["closed_edges"]) >= 1
    assert body["map_overlay"]["flood_geojson"]["type"] == "FeatureCollection"

    # Reject empty / unsupported GeoJSON.
    bad = client.post("/v1/hazards/upload", json={"region": "burgas_south", "geojson": {"type": "Point", "coordinates": [27.8, 42.1]}})
    assert bad.status_code == 422

    # Enforce MAX_GEOJSON_FEATURES limit.
    monkeypatch.setattr(config, "MAX_GEOJSON_FEATURES", 1)
    too_many = {
        "region": "burgas_south",
        "geojson": {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [box]}},
                {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [box]}},
            ],
        },
    }
    assert client.post("/v1/hazards/upload", json=too_many).status_code == 422


def test_voi_rank_orders_uncertain_hospital_crossings_and_caps_20(client):
    gab = network.load_region("gabrovo")
    t0 = time.perf_counter()
    res = voi.rank_crossings(gab, hospitals_first=True, top_n=10)
    elapsed = time.perf_counter() - t0
    assert elapsed < 2.0
    assert res["candidate_count"] <= 20
    assert len(res["recommendations"]) == 10

    net = network.load()
    ranked = voi.rank_crossings(
        net,
        crossing_ids=["X027", "X045"],
        statuses={"X027": "confirmed", "X045": "suspected"},
    )
    rows = {r["id"]: r for r in ranked["recommendations"]}
    assert rows["X027"]["evpi_eur"] == 0
    assert rows["X045"]["evpi_eur"] > 0
    assert ranked["recommendations"][0]["id"] == "X045"

    # API rejects >20 crossing_ids via Pydantic max_length=20.
    too_many = client.post("/v1/voi/rank", json={"crossing_ids": list(net.crossings.keys())[:21]})
    assert too_many.status_code == 422
    ok = client.post("/v1/voi/rank", json={"region": "burgas_south", "crossing_ids": ["X027", "X045"]})
    assert ok.status_code == 200
    assert len(ok.json()["recommendations"]) == 2


def test_datex_url_template_override_and_engine_error_truncation(monkeypatch, tmp_path):
    net = network.load()
    now = datetime(2026, 11, 21, 12, tzinfo=timezone.utc)
    seen_urls = []
    empty_xml = "<d2LogicalModel xmlns='http://datex2.eu/schema/2/2_0'></d2LogicalModel>"

    monkeypatch.setattr(config, "DATEX_URL_TEMPLATE", "https://mirror.example.org/datex/{day}/{cat}.xml")
    monkeypatch.setattr(datex, "URL", datex.DEFAULT_URL)
    monkeypatch.setattr(datex, "_last_text", {})

    async def mirror_get(_http, url, **_kw):
        seen_urls.append(url)
        if "/20261121/" in url:
            return empty_xml
        raise feeds.FeedError("HTTP 404")

    monkeypatch.setattr(datex.feeds, "get", mirror_get)
    _, raws, errs = asyncio.run(datex.poll(None, net, now, None))
    assert errs == [] and len(raws) == len(datex.CATEGORIES)
    assert all(u.startswith("https://mirror.example.org/datex/20261121/") for u in seen_urls)

    # Check engine clean truncation and degraded warnings surface in health dict
    from app.engine import Engine
    from app.store import Store

    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'eng_diag.db'}")
    import importlib
    import app.config as cfg_mod
    importlib.reload(cfg_mod)

    async def _check_engine():
        store = Store()
        await store.start()
        try:
            eng = Engine(store, net)

            class _WarnSrc:
                NAME = datex.NAME
                INTERVAL_S = 300
                MAX_STALE_S = 3600

                async def poll(self, _c, _n, _t, _s):
                    return [], [], ["partial batch cell skipped"]

            await eng.poll(_WarnSrc(), None)
            h = eng.health[datex.NAME]
            assert h["status"] == "degraded"
            assert h["warnings"] == ["partial batch cell skipped"]

            class _FailSrc:
                NAME = datex.NAME
                INTERVAL_S = 300
                MAX_STALE_S = 3600

                async def poll(self, _c, _n, _t, _s):
                    raise feeds.FeedError("; ".join([f"roadworks_r0{i}: ConnectTimeout https://datasheet.api.bg/long/path" for i in range(1, 10)]))

            await eng.poll(_FailSrc(), None)
            err_msg = eng.health[datex.NAME]["last_error"]
            assert err_msg.endswith("…") and not err_msg.endswith(":…") and len(err_msg) <= 385
        finally:
            await store.close()

    try:
        asyncio.run(_check_engine())
    finally:
        importlib.reload(cfg_mod)


def test_http_get_decodes_deflate_and_gzip_streaming_responses(monkeypatch):
    import gzip
    import json
    import zlib

    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/deflate":
            body = zlib.compress(json.dumps({"ok": "deflate"}).encode("utf-8"))
            return httpx.Response(200, content=body, headers={"Content-Encoding": "deflate", "Content-Type": "application/json"})
        if request.url.path == "/too-big":
            body = zlib.compress(json.dumps({"ok": "payload-exceeds-twenty-bytes-after-decompression"}).encode("utf-8"))
            return httpx.Response(200, content=body, headers={"Content-Encoding": "deflate", "Content-Type": "application/json"})
        body = gzip.compress(json.dumps({"ok": "gzip"}).encode("utf-8"))
        return httpx.Response(200, content=body, headers={"Content-Encoding": "gzip", "Content-Type": "application/json"})

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as cl:
            d = await feeds.get_json(cl, "https://example.test/deflate", attempts=1)
            g = await feeds.get_json(cl, "https://example.test/gzip", attempts=1)
            return d, g

    d_res, g_res = asyncio.run(_run())
    assert d_res == {"ok": "deflate"}
    assert g_res == {"ok": "gzip"}

    monkeypatch.setattr(feeds.config, "MAX_HTTP_BYTES", 20)
    with pytest.raises(feeds.FeedError, match="exceeds"):
        feeds._decode_bounded(b"x" * 21, 200, {"Content-Encoding": "gzip"}, "https://example.test/direct-limit", 20)

    async def _run_over_limit():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as cl:
            await feeds.get_json(cl, "https://example.test/too-big", attempts=1)

    with pytest.raises(feeds.FeedError, match="exceeds"):
        asyncio.run(_run_over_limit())


def test_glofas_raises_when_all_cached_river_forecasts_fail(monkeypatch):
    net = network.load()
    cells = sorted({(round(c["lat"], 1), round(c["lon"], 1)) for c in net.crossings.values()})
    ctx = _MemCtx()
    now_ts = time.time()
    for idx, (lat, lon) in enumerate(cells):
        val = {"at": now_ts, "river": idx == 0, **({"p": 10.0, "max": 20.0} if idx == 0 else {})}
        ctx.kv[f"glofas:{lat},{lon}:p{config.GLOFAS_PERCENTILE:g}"] = val

    async def fail_fc(_http, _url, params=None):
        raise feeds.FeedError("DecodingError for https://flood-api.open-meteo.com/v1/flood")

    async def fast_sleep(_s):
        return None

    monkeypatch.setattr(glofas.feeds, "get_json", fail_fc)
    monkeypatch.setattr(glofas.asyncio, "sleep", fast_sleep)
    now = datetime(2026, 11, 23, 8, tzinfo=timezone.utc)
    with pytest.raises(feeds.FeedError, match="DecodingError"):
        asyncio.run(glofas.poll(None, net, now, ctx))


def test_glofas_partial_river_failure_returns_degraded_without_raising(monkeypatch):
    net = network.load()
    cells = sorted({(round(c["lat"], 1), round(c["lon"], 1)) for c in net.crossings.values()})
    assert len(cells) >= 9
    ctx = _MemCtx()
    now_ts = time.time()
    for idx, (lat, lon) in enumerate(cells):
        val = {"at": now_ts, "river": idx < 9, **({"p": 10.0, "max": 20.0} if idx < 9 else {})}
        ctx.kv[f"glofas:{lat},{lon}:p{config.GLOFAS_PERCENTILE:g}"] = val

    calls = []

    async def partial_fc(_http, _url, params=None):
        lats = str(params["latitude"]).split(",")
        calls.append(len(lats))
        if len(calls) == 1:
            return [{"daily": {"time": ["2026-11-23"], "river_discharge": [15.0]}} for _ in lats]
        raise feeds.FeedError("TimeoutError on second batch")

    async def fast_sleep(_s):
        return None

    monkeypatch.setattr(glofas.feeds, "get_json", partial_fc)
    monkeypatch.setattr(glofas.asyncio, "sleep", fast_sleep)
    now = datetime(2026, 11, 23, 8, tzinfo=timezone.utc)
    sigs, _, errs = asyncio.run(glofas.poll(None, net, now, ctx))
    assert calls == [8, 1]
    assert len(sigs) == 8
    assert len(errs) == 1 and "TimeoutError" in errs[0]


def test_datex_connect_timeout_breaks_day_fallback(monkeypatch):
    import httpx

    net = network.load()
    now = datetime(2026, 11, 21, 12, tzinfo=timezone.utc)
    empty_xml = "<d2LogicalModel xmlns='http://datex2.eu/schema/2/2_0'></d2LogicalModel>"

    async def fast_sleep(_s):
        return None

    monkeypatch.setattr(feeds.asyncio, "sleep", fast_sleep)

    # 1. End-to-end via real feeds.get + httpx.MockTransport raising genuine httpx.ConnectTimeout("connection timed out")
    monkeypatch.setattr(datex, "_last_text", {})
    seen_e2e = []

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        seen_e2e.append(str(request.url))
        raise httpx.ConnectTimeout("connection timed out", request=request)

    async def _run_e2e():
        async with httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler)) as cl:
            return await datex.poll(cl, net, now, None)

    with pytest.raises(feeds.FeedError, match="20261121_"):
        asyncio.run(_run_e2e())
    assert seen_e2e and all("20261121_" in u for u in seen_e2e)
    assert not any("20261120_" in u or "20261119_" in u for u in seen_e2e)

    # 2. Direct httpx.ConnectTimeout("connection timed out") raised cleanly (no "ConnectTimeout" substring in str(e))
    monkeypatch.setattr(datex, "_last_text", {})
    seen_direct = []

    async def direct_timeout(_http, url, **_kw):
        seen_direct.append(url)
        raise httpx.ConnectTimeout("connection timed out")

    monkeypatch.setattr(datex.feeds, "get", direct_timeout)
    with pytest.raises(feeds.FeedError):
        asyncio.run(datex.poll(None, net, now, None))
    assert len(seen_direct) == len(datex.CATEGORIES)
    assert all("20261121_" in u for u in seen_direct)
    assert not any("20261120_" in u or "20261119_" in u for u in seen_direct)

    # 3. Preserve existing 404 and ReadError fallback to previous day's DATEX file
    monkeypatch.undo()
    monkeypatch.setattr(feeds.asyncio, "sleep", fast_sleep)
    monkeypatch.setattr(datex, "_last_text", {})
    seen_fallback = []

    def fallback_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen_fallback.append(url)
        if "20261121_" in url:
            if "roadworks_r01" in url:
                return httpx.Response(404, request=request)
            raise httpx.ReadError("connection reset", request=request)
        if "20261120_" in url:
            return httpx.Response(200, text=empty_xml, request=request)
        return httpx.Response(404, request=request)

    async def _run_fallback():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fallback_handler)) as cl:
            return await datex.poll(cl, net, now, None)

    sigs, raws, errs = asyncio.run(_run_fallback())
    assert sigs == [] and errs == [] and len(raws) == len(datex.CATEGORIES)
    assert all("20261120_" in url for url, _ in raws)
    assert any("20261121_" in u for u in seen_fallback)
