"""Regression checks for the local demo and the UI's exact scenario contract."""
import importlib
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import config, costs, main, network
from app.hazard_adapters.base import _min_distance_to_shapes


def test_combined_brief_uses_same_extended_scenario_once(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'demo.db'}")
    monkeypatch.setattr(config, "POLLING", False)
    payload = {
        "region": "burgas_south_rezovo", "crossings": ["X027", "X045"],
        "hours": 48, "journeys": 2500, "occupancy": 1.5, "include_brief": True,
    }
    with TestClient(main.app) as client, patch.object(costs, "evaluate", wraps=costs.evaluate) as evaluate:
        response = client.post("/v1/costs/scenario", json=payload)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["brief"]["headline"] == result["headline"]
        assert result["brief"]["data_gaps"] == result["data_gaps"]
        assert result["brief"]["mode"] == "deterministic_explainer"
        assert result["components"]["C3_isolation"]["people_isolated"] == 2485
        assert evaluate.call_count == 1
        assert client.post("/v1/costs/scenario", json=payload).json() == result
        assert evaluate.call_count == 1
        assert client.get("/v1/situation").json()["polling"] is False


def test_method_range_is_not_a_measured_accuracy_claim():
    net = network.load()
    result = costs.evaluate(net, closed_edges=net.closed_edges(["X027"]), hours=24,
                            journeys=2500, occupancy=1.5, draws=0)
    c1 = result["components"]["C1_detour_delay"]
    method = c1["method_range_person_hours"]
    assert method["low"] <= c1["person_hours"] < c1["proxy_person_hours"] <= method["high"]
    assert "not a confidence interval" in method["basis"]
    assert method["proxy_method"] == "worst_detour_proxy (sensitivity)"
    assert c1["proxy_method"] == "worst_detour_proxy (sensitivity)"
    assert any("fixed no-closure baseline" in gap for gap in result["data_gaps"])


def test_limits_are_independent_behind_trusted_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'proxy.db'}")
    monkeypatch.setattr(config, "POLLING", False)
    monkeypatch.setattr(config, "OPERATOR_KEY", "local-test-key")
    monkeypatch.setattr(config, "TRUSTED_PROXIES", frozenset({"testclient"}))
    monkeypatch.setattr(main, "_compute_cost_scenario", lambda *_: {"ok": True})
    a = {"X-Forwarded-For": "192.0.2.1"}
    b = {"X-Forwarded-For": "192.0.2.2"}
    with TestClient(main.app) as client:
        for _ in range(30):
            assert client.post("/v1/costs/scenario", headers=a, json={}).status_code == 200
        assert client.post("/v1/costs/scenario", headers=a, json={}).status_code == 429
        assert client.post("/v1/costs/scenario", headers=b, json={}).status_code == 200
        report = {"crossing": "X027", "action": "close"}
        for _ in range(10):
            assert client.post("/v1/reports", headers=a, json=report).status_code == 401
        assert client.post("/v1/reports", headers=a, json=report).status_code == 429
        assert client.post("/v1/reports", headers=b, json=report).status_code == 401


def test_demo_overrides_external_services_and_disables_writes(monkeypatch):
    demo = importlib.import_module("scripts.run_demo")
    monkeypatch.setattr("sys.argv", ["run_demo.py", "--port", "8766"])
    for key in ("DATABASE_URL", "POLLING", "KEEPALIVE_MIN", "ANALYST_LLM_ENABLED",
                "OPERATOR_KEY", "TILE_URL", "TRUSTED_PROXIES"):
        monkeypatch.setenv(key, "external-setting")
    with patch("uvicorn.run") as run:
        demo.main()
    import os
    assert os.environ["DATABASE_URL"].startswith("sqlite+aiosqlite:///")
    assert os.environ["ANALYST_LLM_ENABLED"] == os.environ["POLLING"] == "0"
    assert os.environ["OPERATOR_KEY"] == os.environ["TILE_URL"] == ""
    assert run.call_args.kwargs["host"] == "127.0.0.1"
    assert run.call_args.kwargs["proxy_headers"] is False


def test_distance_pruning_preserves_boundary_distance():
    road = [(42.0, 27.0), (42.0, 27.01)]
    ring = [(42.001, 26.9), (42.001, 27.2), (42.2, 27.2), (42.2, 26.9)]
    shapes = [((42.001, 26.9, 42.2, 27.2), ring)]
    full = _min_distance_to_shapes(road, shapes, [], [])
    pruned = _min_distance_to_shapes(road, shapes, [], [], 300.0)
    assert 100 < full < 120
    assert abs(full - pruned) < 0.1
