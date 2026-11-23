"""Pre-event reliability and auditability regression tests (B1, C1, A3)."""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path

from app import costs, network
from app.hazard_adapters import flood

ROOT = Path(__file__).resolve().parent.parent


def test_scenario_cache_does_not_reuse_mutated_nested_outputs(client):
    from app import main

    body = main.CostScenario(crossings=["X027"], hours=24, journeys=1000, draws=0)
    first = main._compute_cost_scenario(client.app.state.net, client.app.state.engine, body)
    original = first["components"]["C1_detour_delay"]["person_hours"]
    first["components"]["C1_detour_delay"]["person_hours"] = -1
    second = main._compute_cost_scenario(client.app.state.net, client.app.state.engine, body)
    assert second["components"]["C1_detour_delay"]["person_hours"] == original
    second["components"]["C1_detour_delay"]["person_hours"] = -2
    third = main._compute_cost_scenario(client.app.state.net, client.app.state.engine, body)
    assert third["components"]["C1_detour_delay"]["person_hours"] == original


def test_replay_changes_invalidate_scenario_and_analyst_caches(client, monkeypatch, tmp_path):
    from app.agent import analyst, tools

    monkeypatch.setattr(tools, "REPLAY_DIR", tmp_path)
    monkeypatch.setenv("ANALYST_LLM_ENABLED", "0")
    path = tmp_path / "emsr000_fire.json"
    path.write_text(json.dumps({"marker": "first"}), encoding="utf-8")

    def match(net, payload, buffer_m=None):
        crossings = ["X027"] if payload["marker"] == "first" else ["X045"]
        return flood.from_closures(net, crossings, event_id="EMSR000", notes=[payload["marker"]])

    monkeypatch.setattr(tools.fire, "from_replay", match)
    request = {"event_id": "EMSR000", "hours": 24, "journeys": 1000, "draws": 0}
    first = client.post("/v1/costs/scenario", json=request)
    assert first.status_code == 200
    before = analyst.explain_scenario(net=client.app.state.net, event_id="EMSR000", journeys=1000)
    path.write_text(json.dumps({"marker": "updated-content"}), encoding="utf-8")
    second = client.post("/v1/costs/scenario", json=request)
    assert second.status_code == 200
    assert first.json()["run"]["run_id"] != second.json()["run"]["run_id"]
    after = analyst.explain_scenario(net=client.app.state.net, event_id="EMSR000", journeys=1000)
    assert before["headline"]["isolation_exposure"]["people_base"] == 0
    assert after["headline"]["isolation_exposure"]["people_base"] > 0
    assert tools.load_replay_fire(client.app.state.net, "EMSR000").notes == ["updated-content"]


def test_scenario_api_respects_draws_and_seed_in_cache_and_manifest(client):
    body = {"crossings": ["X027"], "hours": 24, "journeys": 1000, "include_brief": True}
    no_draws = client.post("/v1/costs/scenario", json={**body, "draws": 0, "seed": 12})
    sampled = client.post("/v1/costs/scenario", json={**body, "draws": 10, "seed": 12})
    other_seed = client.post("/v1/costs/scenario", json={**body, "draws": 10, "seed": 13})
    assert no_draws.status_code == sampled.status_code == other_seed.status_code == 200
    a, b, c = no_draws.json(), sampled.json(), other_seed.json()
    assert a["assumptions"]["monte_carlo_draws"] == 0
    assert a["components"]["C1_detour_delay"]["p50"] is None
    assert "base estimate; sensitivity range unavailable" in a["brief"]["narrative"]
    assert b["assumptions"]["monte_carlo_draws"] == 10
    assert b["assumptions"]["monte_carlo_seed"] == 12
    assert b["components"]["C1_detour_delay"]["p50"] is not None
    assert len({a["run"]["run_id"], b["run"]["run_id"], c["run"]["run_id"]}) == 3
    assert client.post("/v1/costs/scenario", json={**body, "draws": 2001}).status_code == 422
    assert client.post("/v1/costs/scenario", json={**body, "draws": -1}).status_code == 422


def test_run_id_includes_footprint_impacts_and_duration_bounds():
    net = network.load()
    fp = flood.from_closures(net, ["X027"], duration_hours=24)
    changed_facilities = deepcopy(fp)
    changed_facilities.closed_facilities.append(net.data["services"][0])
    changed_displacement = deepcopy(fp)
    changed_displacement.displaced_places.append(net.data["places"][0])
    changed_duration = deepcopy(fp)
    changed_duration.duration_hours.p10_hours = 12
    changed_duration.duration_hours.p90_hours = 48
    runs = [costs.evaluate(net, item, journeys=1000, draws=10) for item in
            (fp, changed_facilities, changed_displacement, changed_duration)]
    assert len({r["run"]["run_id"] for r in runs}) == 4
    assert runs[0]["components"]["C4_service_outage"]["facilities_closed"] != runs[1]["components"]["C4_service_outage"]["facilities_closed"]
    assert runs[0]["components"]["C5_displacement"]["population_displaced"] != runs[2]["components"]["C5_displacement"]["population_displaced"]
    assert costs.evaluate(net, deepcopy(changed_duration), journeys=1000, draws=10)["run"]["run_id"] == runs[3]["run"]["run_id"]


def test_b1_run_manifest_determinism_and_fields(client, monkeypatch):
    monkeypatch.setenv("GIT_SHA", "abc1234")
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)

    net = network.load_region("burgas_south_rezovo")
    expected_net_ver = hashlib.sha256((ROOT / "data" / "burgas_south_rezovo.json").read_bytes()).hexdigest()
    assert net.version == expected_net_ver

    fp = flood.from_closures(net, ["X027"], event_id="X027", duration_hours=24.0)
    r1 = costs.evaluate(net, fp, hours=24.0, journeys=2500.0, occupancy=1.5, draws=10)
    r2 = costs.evaluate(net, fp, hours=24.0, journeys=2500.0, occupancy=1.5, draws=10)

    run1 = r1["run"]
    run2 = r2["run"]
    assert run1["run_id"] == run2["run_id"]
    assert run1["code_version"] == "abc1234"
    assert run1["network_version"] == expected_net_ver
    assert run1["assumption_profile"] == "team_default"
    assert run1["assumption_profile_version"] == "1.0"
    assert run1["hazard_source_ids"] == ["X027"]
    assert run1["generated_at"]
    assert r1["components"] == r2["components"]

    monkeypatch.delenv("GIT_SHA", raising=False)
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    r_dev = costs.evaluate(net, fp, hours=24.0, journeys=2500.0, occupancy=1.5, draws=10)
    assert r_dev["run"]["code_version"] == "dev"
    assert r_dev["run"]["run_id"] == run1["run_id"]

    # Changing any input must change run_id
    r_hours = costs.evaluate(net, fp, hours=48.0, journeys=2500.0, occupancy=1.5, draws=10)
    r_j = costs.evaluate(net, fp, hours=24.0, journeys=2501.0, occupancy=1.5, draws=10)
    r_ct = costs.evaluate(net, fp, hours=24.0, crossing_traffic={"X027": 2500.0}, occupancy=1.5, draws=10)
    r_sea = costs.evaluate(net, fp, hours=24.0, journeys=2500.0, occupancy=1.5, seasonal_multiplier=1.5, draws=10)
    fp_b = flood.from_closures(net, ["X027", "X046"], event_id="X027,X046", duration_hours=24.0)
    r_cr = costs.evaluate(net, fp_b, hours=24.0, journeys=2500.0, occupancy=1.5, draws=10)
    ids = {r["run"]["run_id"] for r in (r_hours, r_j, r_ct, r_sea, r_cr)}
    assert len(ids) == 5 and run1["run_id"] not in ids

    # Scenario and compare endpoints expose complete run manifests
    sc = client.post("/v1/costs/scenario", json={
        "region": "burgas_south_rezovo", "crossings": ["X027"], "hours": 24, "journeys": 2500, "occupancy": 1.5,
    })
    assert sc.status_code == 200
    assert sc.json()["run"]["network_version"] == expected_net_ver

    cmp1 = client.post("/v1/costs/compare", json={})
    cmp2 = client.post("/v1/costs/compare", json={})
    assert cmp1.status_code == 200 and cmp2.status_code == 200
    assert cmp1.json()["run"]["run_id"] == cmp2.json()["run"]["run_id"]
    assert cmp1.json()["run"]["assumption_profile"] == "team_default"
    assert cmp1.json()["run"]["hazard_source_ids"] == ["tsarevo_s1_x027_x045"]
    cmp_chg = client.post("/v1/costs/compare", json={"bypass_setup_eur": 12000})
    assert cmp_chg.status_code == 200
    assert cmp_chg.json()["run"]["run_id"] != cmp1.json()["run"]["run_id"]


def test_c1_http_get_enforces_explicit_timeout():
    import asyncio
    from app import http as feeds

    class HangingClient:
        async def get(self, url, headers=None, params=None):
            await asyncio.sleep(0.5)
            return None

    async def _run():
        try:
            await feeds.get(HangingClient(), "https://example.invalid/feed", attempts=1, timeout=0.05)
        except feeds.FeedError as err:
            return str(err)
        raise AssertionError("Expected FeedError on timeout")

    msg = asyncio.run(_run())
    assert "TimeoutError" in msg


def test_c1_all_sources_failing_degrades_gracefully_and_preserves_cost_anchors(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import config, http as feeds, main
    from app.sources import SLUG

    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'c1_degrade.db'}")
    monkeypatch.setattr(config, "POLLING", False)
    monkeypatch.setattr(config, "OPERATOR_KEY", "c1-test-key")

    exc_cycle = [
        TimeoutError("upstream timed out"),
        RuntimeError("unexpected parser crash"),
        feeds.FeedError("HTTP 503"),
        ConnectionError("connection reset"),
        TimeoutError(),
    ]
    for idx, mod in enumerate(SLUG.values()):
        err = exc_cycle[idx % len(exc_cycle)]

        async def _boom(client, net, t, store, _e=err):
            raise _e

        monkeypatch.setattr(mod, "poll", _boom)

    with TestClient(main.app) as client:
        for slug in SLUG:
            res = client.post(f"/v1/admin/poll/{slug}", headers={"X-Operator-Key": "c1-test-key"})
            assert res.status_code == 200
            assert res.json()["status"] == "error"
            assert res.json()["last_error"]

        sit = client.get("/v1/situation")
        assert sit.status_code == 200
        srcs = sit.json()["sources"]
        assert len(srcs) == len(SLUG)
        for src in srcs:
            assert src["status"] == "error"
            assert "last_ok_at" in src
            assert src["last_error"]

        # Seed an old ok snapshot on one source -> status becomes "stale" with last_ok_at preserved
        first_name = next(iter(SLUG.values())).NAME
        second_slug = list(SLUG.keys())[1]
        stale_ts = "2020-01-01T00:00:00+00:00"
        eng = client.app.state.engine
        eng.health[first_name].update(status="ok", last_ok=stale_ts, last_error=None)
        client.post(f"/v1/admin/poll/{second_slug}", headers={"X-Operator-Key": "c1-test-key"})
        sit_stale = client.get("/v1/situation").json()
        first_view = next(s for s in sit_stale["sources"] if s["source"] == first_name)
        assert first_view["status"] == "stale"
        assert first_view["last_ok_at"] == stale_ts
        assert first_view["expired"] is True

        # Scenario & cost paths still return 200 with exact A1/S2 anchors
        expected = [
            (["X027"], 270, 0.0, 0),
            (["X045"], 0, 42.44619147, 2485),
            (["X027", "X045"], 235, 42.44619147, 2485),
        ]
        for cids, exp_c1, exp_missed, exp_iso in expected:
            r = client.post("/v1/costs/scenario", json={
                "region": "burgas_south_rezovo", "crossings": cids, "hours": 24, "journeys": 2500, "occupancy": 1.5,
            })
            assert r.status_code == 200
            body = r.json()
            assert body["components"]["C1_detour_delay"]["person_hours"] == exp_c1
            assert body["components"]["C1_detour_delay"]["blocked_journeys_per_day"] == exp_missed
            assert body["components"]["C3_isolation"]["people_isolated"] == exp_iso

        r_s2 = client.post("/v1/costs/scenario", json={
            "region": "emsr738", "event_id": "EMSR738", "traffic_mode": "road_class_default",
        })
        assert r_s2.status_code == 200
        assert r_s2.json()["components"]["C3_isolation"]["people_isolated"] == 552


def test_a3_compare_guards_non_default_region_and_labels_fixture(client):
    for bad_body in (
        {"region": "gabrovo"},
        {"region": "emsr738", "crossing_a": "X059"},
        {"region": "burgas_south"},
        {"region": ""},
    ):
        res = client.post("/v1/costs/compare", json=bad_body)
        assert res.status_code == 422, f"Expected 422 for {bad_body}, got {res.status_code}"
        detail = res.json()["detail"].lower()
        assert "crossing_a" in detail and "crossing_b" in detail

    default_res = client.post("/v1/costs/compare", json={})
    assert default_res.status_code == 200
    default_body = default_res.json()
    assert default_body["case_study"]["is_fixture"] is True
    assert default_body["case_study"]["dynamic_from_network"] is False
    assert "case-study fixture, not computed from your inputs" in default_body["data_gaps"]

    dyn_res = client.post("/v1/costs/compare", json={
        "region": "burgas_south", "crossing_a": "X027", "crossing_b": "X045",
    })
    assert dyn_res.status_code == 200
    dyn_body = dyn_res.json()
    assert dyn_body["case_study"]["dynamic_from_network"] is True
    assert "case-study fixture, not computed from your inputs" not in dyn_body["data_gaps"]


def test_e2_assumptions_bounds_and_server_422_validation(client):
    from app import assumptions

    r_assump = client.get("/v1/assumptions")
    assert r_assump.status_code == 200
    bounds = r_assump.json()["bounds"]
    assert bounds == assumptions.INPUT_BOUNDS
    for key in (
        "hours", "journeys", "journeys_a", "occupancy", "seasonal_multiplier",
        "value_of_time", "value_of_time_eur", "daily_isolation_eur_per_person",
        "repair_days_a", "repair_days_b", "bypass_days_b", "bypass_setup_eur",
        "crews", "budget_eur",
    ):
        assert key in bounds and "min" in bounds[key] and "max" in bounds[key]

    bad_scenarios = [
        {"region": "burgas_south_rezovo", "crossings": ["X027"], "hours": 0},
        {"region": "burgas_south_rezovo", "crossings": ["X027"], "hours": -5},
        {"region": "burgas_south_rezovo", "crossings": ["X027"], "hours": 5000},
        {"region": "burgas_south_rezovo", "crossings": ["X027"], "hours": 24, "seasonal_multiplier": 0.5},
        {"region": "burgas_south_rezovo", "crossings": ["X027"], "hours": 24, "seasonal_multiplier": 6.0},
        {"region": "burgas_south_rezovo", "crossings": ["X027"], "hours": 24, "journeys": -1},
        {"region": "burgas_south_rezovo", "crossings": ["X027"], "hours": 24, "journeys": 500000},
        {"region": "burgas_south_rezovo", "crossings": ["X027"], "hours": 24, "journeys": 1000, "occupancy": 0.5},
        {"region": "burgas_south_rezovo", "crossings": ["X027"], "hours": 24, "journeys": 1000, "value_of_time": 999},
    ]
    for bad in bad_scenarios:
        res = client.post("/v1/costs/scenario", json=bad)
        assert res.status_code == 422, f"Expected 422 for scenario {bad}, got {res.status_code}"
        assert res.json().get("detail")

    bad_compares = [
        {"journeys_a": -1},
        {"journeys_a": 300000},
        {"seasonal_multiplier": 8.0},
        {"value_of_time_eur": 300},
        {"daily_isolation_eur_per_person": 900},
        {"repair_days_a": 0},
        {"repair_days_b": 100},
        {"repair_days_b": 3.0, "bypass_days_b": 5.0},
        {"stock_depletion_multiplier": 0.5},
        {"bypass_setup_eur": -100},
    ]
    for bad in bad_compares:
        res = client.post("/v1/costs/compare", json=bad)
        assert res.status_code == 422, f"Expected 422 for compare {bad}, got {res.status_code}"
        assert res.json().get("detail")

    # Unknown traffic never substitutes 0 EUR
    r_unk_scen = client.post("/v1/costs/scenario", json={
        "region": "burgas_south_rezovo", "crossings": ["X027"], "hours": 24, "journeys": None, "traffic_mode": "user",
    })
    assert r_unk_scen.status_code == 200
    c1_unk = r_unk_scen.json()["components"]["C1_detour_delay"]
    assert c1_unk["status"] == "unknown"
    assert c1_unk["traffic_input_source"] == "unknown"
    assert c1_unk["person_hours"] is None

    r_unk_cmp = client.post("/v1/costs/compare", json={"journeys_a": None})
    assert r_unk_cmp.status_code == 200
    cmp_opts = r_unk_cmp.json()["options"]
    assert all(o["c1_detour_eur"] is None for o in cmp_opts)
    assert all(o["science_indirect_breakdown"]["comprehensive_indirect_eur"] is None for o in cmp_opts)


def test_f1_s1_phases_sourced_schema_and_api(client):
    import json
    import re
    from datetime import datetime

    phases_path = ROOT / "data" / "scenarios" / "s1_phases.json"
    assert phases_path.is_file()
    raw = phases_path.read_text(encoding="utf-8")
    assert "€" not in raw and not re.search(r"\bEUR\b", raw)
    disk_data = json.loads(raw)

    res = client.get("/v1/scenarios/s1/phases")
    assert res.status_code == 200
    api_data = res.json()
    assert api_data == disk_data
    assert api_data["historical_loss_eur"] is None

    phases = api_data["phases"]
    assert [p["date_range"] for p in phases] == ["2023-09-05..2023-09-07", "2023-09-07..2023-09-27", "2023-09-27.."]
    assert [p["status"] for p in phases] == ["assumed", "established", "announced"]
    for p in phases:
        assert p["source_url"].startswith("https://")
        assert datetime.fromisoformat(p["retrieved_at"]).tzinfo is not None
        assert p["status"] in {"established", "announced", "assumed"}
    assert phases[1]["geometry"] == "unknown"
    assert phases[1]["exact_hours"] == "unknown"
    assert phases[1]["vehicle_restrictions"] == "unknown"


def test_d2_strict_csp_offline_live_and_no_inline_styles():
    from app import main

    offline_csp = main._build_csp("")
    assert "img-src 'self' data:;" in offline_csp
    assert "openstreetmap" not in offline_csp
    assert "'unsafe-inline'" not in offline_csp
    for d in ("default-src 'self'", "script-src 'self'", "style-src 'self'", "connect-src 'self'", "frame-ancestors 'none'"):
        assert d in offline_csp

    live_csp = main._build_csp("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png")
    assert "img-src 'self' data: https://*.tile.openstreetmap.org;" in live_csp
    assert "'unsafe-inline'" not in live_csp

    for static_name in ("index.html", "app.js"):
        src = (ROOT / "app" / "static" / static_name).read_text(encoding="utf-8")
        assert "style=" not in src, f"Inline style= found in {static_name}"
        assert "onclick=" not in src, f"Inline onclick= found in {static_name}"
        assert "<style" not in src.lower(), f"Inline <style> tag found in {static_name}"


def test_c2_ready_endpoint_fields_no_secrets_and_503_when_unready(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import config, main

    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'c2_ready.db'}")
    monkeypatch.setenv("GIT_SHA", "deadbeef")
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    monkeypatch.setenv("ANALYST_LLM_ENABLED", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-gemini-key")
    monkeypatch.setattr(config, "POLLING", False)
    monkeypatch.setattr(config, "OPERATOR_KEY", "super-secret-op-key")
    monkeypatch.setattr(config, "TILE_URL", "")

    with TestClient(main.app) as client:
        res = client.get("/v1/ready")
        assert res.status_code == 200
        raw = res.text
        for secret in ("super-secret-op-key", "super-secret-gemini-key", "c2_ready.db", ":///", "postgresql://"):
            assert secret not in raw
        body = res.json()
        assert body["status"] == "ready"
        assert body["ready"] is True
        assert body["code_version"] == "deadbeef"
        assert body["database"]["ok"] is True
        assert body["database"]["kind"] == "sqlite+aiosqlite"
        assert body["networks"]["ok"] is True
        assert "burgas_south" in body["networks"]["available"]
        assert isinstance(body["sources"], list) and len(body["sources"]) > 0
        for s in body["sources"]:
            assert {"source", "status", "last_ok_at", "age_s", "expired"} <= set(s.keys())
        assert body["polling_enabled"] is False
        assert body["llm_enabled"] is True
        assert body["demo_mode"] is False  # OPERATOR_KEY is set

        monkeypatch.setattr(config, "OPERATOR_KEY", "")
        res_demo = client.get("/v1/ready")
        assert res_demo.status_code == 200
        assert res_demo.json()["demo_mode"] is True

        async def _db_down():
            return False

        monkeypatch.setattr(client.app.state.store, "ping", _db_down)
        res_unready = client.get("/v1/ready")
        assert res_unready.status_code == 503
        unready_body = res_unready.json()
        assert unready_body["ready"] is False
        assert unready_body["status"] == "not_ready"
        assert unready_body["database"]["ok"] is False

        # /v1/health stays cheap & 200 even when readiness fails
        assert client.get("/v1/health").status_code == 200


def test_e4_wcag_contrast_and_accessibility_guards():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    css = (root / "app" / "static" / "style.css").read_text(encoding="utf-8")
    js = (root / "app" / "static" / "app.js").read_text(encoding="utf-8")

    # Extract :root hex color variables for WCAG 2.1 AA contrast assertions (>= 4.5:1 normal text).
    root_match = re.search(r":root\s*\{(.*?)\}", css, re.DOTALL)
    assert root_match, ":root block missing from style.css"
    tokens = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", root_match.group(1)))

    def _rel_lum(hex_color: str) -> float:
        h = hex_color.lstrip("#")
        vals = [int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in vals]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    def _contrast(fg_tok: str, bg_tok: str) -> float:
        l1, l2 = sorted((_rel_lum(tokens[fg_tok]), _rel_lum(tokens[bg_tok])), reverse=True)
        return (l1 + 0.05) / (l2 + 0.05)

    for bg in ("--bg", "--panel", "--surface"):
        for fg in ("--text", "--paper", "--muted", "--accent-bright", "--accent-soft", "--cell-bad", "--cell-warn", "--cell-good", "--ok", "--suspected"):
            ratio = _contrast(fg, bg)
            assert ratio >= 4.5, f"WCAG AA contrast fail: {fg} ({tokens[fg]}) on {bg} ({tokens[bg]}) = {ratio:.2f}"

    for fg, bg in (
        ("--pill-warn-fg", "--pill-warn-bg"),
        ("--pill-bad-fg", "--pill-bad-bg"),
        ("--pill-ok-fg", "--pill-ok-bg"),
        ("--pill-rep-fg", "--pill-rep-bg"),
        ("--badge-gal-fg", "--badge-gal-bg"),
    ):
        ratio = _contrast(fg, bg)
        assert ratio >= 4.5, f"WCAG AA pill contrast fail: {fg} on {bg} = {ratio:.2f}"

    assert "*:focus-visible" in css and "outline:" in css
    assert ".txt-confirmed { color:var(--cell-bad); }" in css
    assert ".txt-reported { color:var(--cell-warn); }" in css
    assert ".callout.warn .muted { color:var(--pill-warn-fg); }" in css
    mobile_block = css.split("@media (max-width: 520px)")[1].split("@media print")[0]
    assert ".why-dl" in mobile_block and ".seg" in mobile_block and ".table-wrap" in mobile_block

    # Non-color priority cues & generalized keyboard activation
    assert "P1 #1" in js and "P2 #11" in js and "P3 #31" in js
    assert "tier-tag" in js and 'aria-hidden="true"' in js
    assert '[data-action]' in js and 'e.key !== "Enter" && e.key !== " "' in js
