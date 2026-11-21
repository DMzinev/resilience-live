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
