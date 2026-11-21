"""Bounds on untrusted input: HTTP bodies, XML, GeoJSON, raw payload storage, CORS/CSP headers."""
from __future__ import annotations

import asyncio
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app import config, main, network
from app import http as http_mod
from app.hazard_adapters.base import match_network_to_geometry
from app.sources import datex, flood_extent
from app.store import Store


def test_http_validators_bounded_lru_and_max_bytes(monkeypatch):
    http_mod._validators.clear()
    monkeypatch.setattr(config, "MAX_HTTP_BYTES", 64)

    seen_urls = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if "huge" in str(request.url):
            return httpx.Response(200, content=b"x" * 128, headers={"content-type": "text/plain"})
        return httpx.Response(
            200,
            content=b"ok",
            headers={"etag": f"e-{len(seen_urls)}", "last-modified": "Wed, 20 Nov 2026 00:00:00 GMT"},
        )

    async def run():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            for i in range(600):
                await http_mod.get(client, f"https://example.test/feed/{i}.xml", conditional=True)
            assert len(http_mod._validators) <= 512
            with pytest.raises(http_mod.FeedError, match="exceeds"):
                await http_mod.get(client, "https://example.test/huge.xml", attempts=1)

    asyncio.run(run())


def test_datex_rejects_doctype_and_entity_expansion():
    net = network.load_region("burgas_south")
    now = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    bomb = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<!DOCTYPE d2LogicalModel [<!ENTITY a "x"><!ENTITY b "&a;&a;">]>'
        '<d2LogicalModel xmlns="http://datex2.eu/schema/2/2_0">&b;</d2LogicalModel>'
    )
    with pytest.raises(ET.ParseError):
        datex.records(bomb, "roadworks_r01", net, now, "test")


def test_flood_extent_rejects_oversized_geojson(monkeypatch):
    net = network.load_region("burgas_south")
    now = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(config, "MAX_GEOJSON_FEATURES", 3)
    gj = {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [27.8, 42.1]}} for _ in range(4)],
    }
    with pytest.raises(http_mod.FeedError, match="features"):
        flood_extent.signals_from(gj, net, "GFM", "ref", now)


def test_store_marks_unavailable_on_db_error_and_truncates_large_raw(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'store_hardening.db'}")
    monkeypatch.setattr(config, "MAX_RAW_BODY_CHARS", 20)

    async def run():
        s = Store()
        await s.start()
        assert s.ok is True
        await s.save_raw("src", "https://example.test/f.xml", "A" * 100)
        rows = await s.raw_list(5)
        body = (await s.raw(rows[0]["id"]))["body"]
        assert len(body) < 60 and "[truncated]" in body

        async def broken(_conn):
            raise RuntimeError("connection lost")

        await s._run(broken)
        assert s.ok is False
        assert "RuntimeError" in (s.error or "")
        assert "connection lost" not in s.error  # the public snapshot must not carry DB messages

        reconnected = await s.reconnect()
        assert reconnected is True
        assert s.ok is True
        await s.close()

    asyncio.run(run())


def test_main_security_cors_raw_csp_lru_and_sse_snapshot(tmp_path, monkeypatch):
    import importlib
    from collections import OrderedDict

    with monkeypatch.context() as mp:
        mp.setenv("POLLING", "0")
        mp.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'api_hardening.db'}")
        mp.setenv("ALLOWED_ORIGINS", "https://ops.example.eu")
        importlib.reload(config)
        importlib.reload(main)

        with TestClient(main.app) as client:
            assert client.app.state.engine.snapshot_json is not None

            disallowed = client.get("/v1/health", headers={"Origin": "https://evil.example"})
            assert "access-control-allow-origin" not in disallowed.headers
            allowed = client.get("/v1/health", headers={"Origin": "https://ops.example.eu"})
            assert allowed.headers.get("access-control-allow-origin") == "https://ops.example.eu"

            async def seed():
                await client.app.state.store.save_raw("test", "https://example.test/x.xml", "<root/>")
                return (await client.app.state.store.raw_list(1))[0]["id"]

            rid = asyncio.run(seed())
            raw_res = client.get(f"/v1/raw/{rid}")
            assert raw_res.status_code == 200
            assert "sandbox" in (raw_res.headers.get("content-security-policy") or "")

            assert isinstance(main._COST_SCENARIO_CACHE, OrderedDict)
            r1 = client.post("/v1/costs/scenario", json={"crossings": ["X045"]})
            assert r1.status_code == 200
            with main._COST_SCENARIO_LOCK:
                keys = list(main._COST_SCENARIO_CACHE.keys())
                first_key = keys[0]
                for idx in range(70):
                    main._cache_scenario_result(("k", idx), {"ok": idx})
                assert ("k", 69) in main._COST_SCENARIO_CACHE
                assert first_key not in main._COST_SCENARIO_CACHE
                assert len(main._COST_SCENARIO_CACHE) == main._MAX_COST_SCENARIO_CACHE

    importlib.reload(config)
    importlib.reload(main)


def test_spatial_grid_matcher_preserves_exact_polygon_match():
    net = network.load_region("burgas_south")
    c = net.crossings["X045"]
    lat, lon = c["lat"], c["lon"]
    ring = [[lon - 0.002, lat - 0.002], [lon + 0.002, lat - 0.002],
            [lon + 0.002, lat + 0.002], [lon - 0.002, lat + 0.002], [lon - 0.002, lat - 0.002]]
    distractors = [
        {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[24.0 + i * 0.01, 41.0],
                                                                              [24.005 + i * 0.01, 41.0],
                                                                              [24.005 + i * 0.01, 41.005],
                                                                              [24.0 + i * 0.01, 41.005],
                                                                              [24.0 + i * 0.01, 41.0]]]}}
        for i in range(100)
    ]
    gj = {
        "type": "FeatureCollection",
        "features": distractors + [{"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]}}],
    }
    closed, affected, _, _ = match_network_to_geometry(net, gj, buffer_m=50.0)
    assert "X045" in affected and closed
