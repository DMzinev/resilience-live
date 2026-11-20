"""Phase C tests: EU data sovereignty (no external CDN, configurable EU tiles, EU LLM, tamper-evident audit chain, multi-feed flood extent, EU container files)."""
from __future__ import annotations

import asyncio
import importlib
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import update

from app import config, main, network
from app.agent import analyst
from app.sources import flood_extent
from app.store import Store

ROOT = Path(__file__).resolve().parent.parent


def test_index_html_has_no_external_cdn_and_uses_vendored_leaflet():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "unpkg.com" not in html
    assert "/static/vendor/leaflet/leaflet.css" in html
    assert "/static/vendor/leaflet/leaflet.js" in html
    assert (ROOT / "app" / "static" / "vendor" / "leaflet" / "leaflet.css").is_file()
    assert (ROOT / "app" / "static" / "vendor" / "leaflet" / "leaflet.js").is_file()


def test_configurable_eu_tile_url_propagates_to_network_and_health(tmp_path, monkeypatch):
    with monkeypatch.context() as mp:
        mp.setenv("POLLING", "0")
        mp.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'eu_tiles.db'}")
        mp.setenv("TILE_URL", "https://tiles.eu-sovereign.example/{z}/{x}/{y}.png")
        mp.setenv("TILE_ATTRIBUTION", "EU Sovereign Tile Mirror")
        importlib.reload(config)
        importlib.reload(main)

        with TestClient(main.app) as client:
            h = client.get("/v1/health").json()
            assert h["tile_url"] == "https://tiles.eu-sovereign.example/{z}/{x}/{y}.png"
            net_body = client.get("/v1/network").json()
            assert net_body["tile_url"] == "https://tiles.eu-sovereign.example/{z}/{x}/{y}.png"
            assert net_body["tile_attribution"] == "EU Sovereign Tile Mirror"
            assert client.get("/static/vendor/leaflet/leaflet.js").status_code == 200
            assert client.get("/static/vendor/leaflet/leaflet.css").status_code == 200
            assert client.get("/static/vendor/leaflet/images/layers.png").status_code == 200

    importlib.reload(config)
    importlib.reload(main)


def test_eu_llm_endpoint_validated_and_secret_scrubbed(monkeypatch):
    monkeypatch.setenv("ANALYST_LLM_ENABLED", "1")
    monkeypatch.setenv("EU_LLM_BASE_URL", "https://eu-mistral.example/v1")
    monkeypatch.setenv("EU_LLM_API_KEY", "SECRET-EU-TOKEN-999")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    net = network.load_region("burgas_south")

    def fake_eu_ok(prompt, base_url, api_key, model):
        assert base_url == "https://eu-mistral.example/v1"
        assert api_key == "SECRET-EU-TOKEN-999"
        return {
            "headline": "X027 disruption in burgas_south.",
            "top_settlements": [],
            "priority_actions": [{"action": "Verify X027", "reason": "Confirmed edge closure", "evidence_ids": ["X027"]}],
            "assumptions": [],
            "data_gaps": ["Daily traffic volume (journeys/day) not supplied; detour delay C1 is unknown."],
            "confidence": "low",
            "narrative": "Detour analysis completed for X027 across 24.0 hours.",
        }

    monkeypatch.setattr(analyst, "_call_eu_llm", fake_eu_ok)
    out = analyst.explain_scenario(net=net, crossings=["X027"], hours=24.0, use_cache=False)
    assert out["mode"] == "eu_llm_validated"

    def fake_eu_boom(prompt, base_url, api_key, model):
        raise RuntimeError(f"Auth error with {api_key}")

    monkeypatch.setattr(analyst, "_call_eu_llm", fake_eu_boom)
    fallback = analyst.explain_scenario(net=net, crossings=["X027"], hours=24.0, use_cache=False)
    assert fallback["mode"] == "deterministic_explainer"
    assert "SECRET-EU-TOKEN-999" not in (fallback.get("llm_fallback_reason") or "")
    assert "[REDACTED]" in (fallback.get("llm_fallback_reason") or "")


def test_tamper_evident_audit_chain_and_actor_attribution(tmp_path, monkeypatch):
    with monkeypatch.context() as mp:
        mp.setenv("POLLING", "0")
        mp.setenv("OPERATOR_KEY", "op-key-123")
        mp.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'audit_chain.db'}")
        importlib.reload(config)
        importlib.reload(main)

        with TestClient(main.app) as client:
            r1 = client.post(
                "/v1/reports",
                json={"crossing": "X045", "action": "close", "note": "Bridge submerged"},
                headers={"X-Operator-Key": "op-key-123", "X-Operator-Actor": "dispatcher.ruse@mvr.bg"},
            )
            assert r1.status_code == 200
            r2 = client.post(
                "/v1/reports",
                json={"crossing": "X045", "action": "open", "note": "Water receded"},
                headers={"X-Operator-Key": "op-key-123", "X-Operator-Actor": "dispatcher.burgas@mvr.bg"},
            )
            assert r2.status_code == 200

            store: Store = client.app.state.store
            check_ok = asyncio.run(store.verify_audit_chain())
            assert check_ok["ok"] is True
            assert check_ok["entries"] == 2
            assert client.get("/v1/health").json()["database"]["audit_chain_ok"] is True

            # Simulate out-of-band DB row tampering and confirm verifier catches broken hash
            from app.store import operator_audit_chain

            async def tamper(conn):
                await conn.execute(
                    update(operator_audit_chain).where(operator_audit_chain.c.id == 1).values(action="report")
                )

            asyncio.run(store._run(tamper))
            check_tampered = asyncio.run(store.verify_audit_chain())
            assert check_tampered["ok"] is False
            assert check_tampered["broken_id"] == 1

    importlib.reload(config)
    importlib.reload(main)


def test_multi_url_flood_extent_ingests_gfm_and_cems_del(monkeypatch):
    net = network.load_region("burgas_south")
    c = net.crossings["X045"]
    ring = [[c["lon"] - 0.001, c["lat"] - 0.001], [c["lon"] + 0.001, c["lat"] - 0.001],
            [c["lon"] + 0.001, c["lat"] + 0.001], [c["lon"] - 0.001, c["lat"] + 0.001], [c["lon"] - 0.001, c["lat"] - 0.001]]
    gj = {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]}}]}

    def handler(req: httpx.Request) -> httpx.Response:
        if "gfm" in str(req.url):
            return httpx.Response(200, json={"type": "FeatureCollection", "features": []})
        return httpx.Response(200, json=gj)

    monkeypatch.setattr(config, "FLOOD_EXTENT_URL", "https://eu.example/gfm.geojson,https://eu.example/cems_del.geojson")
    now = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            sigs, raws, errs = await flood_extent.poll(client, net, now, None)
            assert len(raws) == 2
            assert not errs
            assert len(sigs) == 1 and "X045" in sigs[0]["crossings"]

    asyncio.run(run())


def test_eu_deployment_artifacts_exist():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    compose = (ROOT / "compose.eu.yml").read_text(encoding="utf-8")
    assert "USER " in dockerfile and "uvicorn" in dockerfile and "app.main:app" in dockerfile
    assert "postgres:16" in compose and "ALLOWED_ORIGINS" in compose
