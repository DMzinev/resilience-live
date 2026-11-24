"""Academic rigor tests for VOI dimensional/road-class fixes and Bruneau resilience integrals."""
from __future__ import annotations

from app import assumptions, network, repair_plan, voi


def test_voi_road_class_traffic_and_severed_unit_rigor(client):
    # Synthetic network verifying OSM highway tag lookup and _link stripping.
    synth = network.Network({
        "region": "synth_test",
        "nodes": [[42.0, 27.0], [42.01, 27.01], [42.02, 27.02]],
        "edges": [
            {"a": 0, "b": 1, "km": 1.0, "min": 1.0, "oneway": False, "road": "1", "highway": "primary_link"},
            {"a": 1, "b": 2, "km": 1.0, "min": 1.0, "oneway": False, "road": "local", "highway": "residential"},
        ],
        "crossings": [
            {"id": "S1", "name": "Primary link", "road": "1", "lat": 42.005, "lon": 27.005, "edges": [0]},
            {"id": "S2", "name": "Residential", "road": "local", "lat": 42.015, "lon": 27.015, "edges": [1]},
            {"id": "S3", "name": "No edges", "road": None, "lat": 42.0, "lon": 27.0, "edges": []},
        ],
        "hospitals": [{"node": 0, "name": "H0", "lat": 42.0, "lon": 27.0}],
        "places": [],
    })
    assert voi._crossing_road_class_traffic(synth, "S1") == assumptions.ROAD_CLASS_DEFAULT_TRAFFIC["primary"]
    assert voi._crossing_road_class_traffic(synth, "S2") == assumptions.ROAD_CLASS_DEFAULT_TRAFFIC["fallback"]
    assert voi._crossing_road_class_traffic(synth, "S3") == assumptions.ROAD_CLASS_DEFAULT_TRAFFIC["fallback"]

    # Real burgas_south network: road-class lookup without 350.0 magic multiplier + severed dimensional fix.
    net = network.load()
    assert voi._crossing_road_class_traffic(net, "X005") == 2500
    assert voi._crossing_road_class_traffic(net, "X027") == 1200
    assert voi._crossing_road_class_traffic(net, "X045") == 600
    assert voi._crossing_road_class_traffic(net, "X014") == 250

    ranked = voi.rank_crossings(
        net,
        crossing_ids=["X027", "X005", "X045", "X063"],
        statuses={"X027": "confirmed", "X005": "reported", "X045": "suspected"},
        failure_probs={"X063": 0.25},
        hours=24.0,
    )
    rows = {r["id"]: r for r in ranked["recommendations"]}

    # X027: open detour with 3 affected settlements uses secondary default (1200 veh/day), not 3*350=1050.
    r27 = rows["X027"]
    raw_detour_27 = net.detour("X027", net.closed_edges(["X027"]))
    expected_detour_harm_27 = (
        1200 * 1.0 * assumptions.DEFAULT_OCCUPANCY * (raw_detour_27 / 60.0) * assumptions.DEFAULT_VALUE_OF_TIME_EUR
    )
    assert r27["traffic_assumed_veh_day"] == 1200
    assert r27["traffic_basis"] == "road_class_default_assumed"
    assert r27["closure_harm_eur"] == round(expected_detour_harm_27)
    assert r27["evpi_eur"] == 0
    assert r27["evpi_symmetric_action_eur"] == 0

    # X005: hospital access loss without disconnection (p = 0.75 -> 0 < symmetric EVPI <= variance proxy).
    r05 = rows["X005"]
    assert r05["traffic_assumed_veh_day"] == 2500
    assert r05["traffic_basis"] == "road_class_default_assumed"
    assert r05["population_disconnected"] == 0
    assert r05["hospital_access_loss_only_people"] == r05["population_losing_access"]
    assert 0 < r05["evpi_symmetric_action_eur"] <= r05["evpi_eur"]

    # X063: supplied prior p = 0.25.
    r63 = rows["X063"]
    assert r63["prior_basis"] == "assumed_prior"
    assert 0 < r63["evpi_symmetric_action_eur"] <= r63["evpi_eur"]

    # X045: severed crossing must have zero detour harm (no hosp_lost * days * VOT dimensional bug).
    r45 = rows["X045"]
    assert r45["detour_min"] is None
    assert r45["traffic_assumed_veh_day"] is None
    assert r45["traffic_basis"] == "not_applicable_severed"
    assert r45["closure_harm_eur"] == round(
        r45["population_disconnected"] * 1.0 * assumptions.DEFAULT_DAILY_ISOLATION_COST_EUR
    )
    assert r45["hospital_access_loss_only_people"] == max(
        0, r45["population_losing_access"] - r45["population_disconnected"]
    )
    assert r45["evpi_eur"] > 0
    assert r45["evpi_symmetric_action_eur"] == r45["evpi_eur"]  # p=0.5: 0.25*H == 0.5*min(0.5,0.5)*H

    # Top-level basis notes and bilingual caveats.
    assert "p*(1-p)*H" in ranked["uncertainty_proxy_basis"]
    assert "evpi_symmetric_action_eur" in ranked["uncertainty_proxy_basis"]
    assert "uncalibrated" in ranked["prior_basis_note"].lower()
    assert "assumed road-class" in ranked["caveat_en"].lower()
    assert "VOI / EVPI" in ranked["caveat_bg"] and "некалибрирани" in ranked["caveat_bg"]

    # HTTP response forwards all rigor fields.
    resp = client.post("/v1/voi/rank", json={"region": "burgas_south", "crossing_ids": ["X045", "X027"]})
    assert resp.status_code == 200
    body = resp.json()
    assert "caveat_en" in body and "caveat_bg" in body
    assert body["recommendations"][0]["traffic_basis"] == "not_applicable_severed"


def test_repair_plan_bruneau_resilience_integral_synthetic_and_gabrovo(client):
    # Exact hand-checked Bruneau (2003) step integral on 2 identical units (duration=4d, weight=0.5 each).
    two_units = {
        "region_key": "synthetic_two",
        "units": [
            {"id": "U1", "name": "Unit 1", "cost_eur": 100_000, "time_days": 4.0, "share_a": 0.0, "share_b": 0.5, "share_c": 0.0, "greedy_step": 1},
            {"id": "U2", "name": "Unit 2", "cost_eur": 100_000, "time_days": 4.0, "share_a": 0.0, "share_b": 0.5, "share_c": 0.0, "greedy_step": 2},
        ],
    }
    p1 = repair_plan.plan_repairs(crews=1, priority_data=two_units)
    p2 = repair_plan.plan_repairs(crews=2, priority_data=two_units)
    assert p1["totals"]["integrated_harm_days"] == 6.0
    assert p1["totals"]["single_crew_integrated_harm_days"] == 6.0
    assert p1["totals"]["resilience_gain_pct"] == 0.0
    assert p1["totals"]["residual_unfunded_harm_share"] == 0.0

    assert p2["totals"]["integrated_harm_days"] == 4.0
    assert p2["totals"]["single_crew_integrated_harm_days"] == 6.0
    assert p2["totals"]["resilience_gain_pct"] == 33.3
    assert p2["totals"]["residual_unfunded_harm_share"] == 0.0

    # Budget funding only 1 of 2 identical units leaves 0.5 residual harm.
    p_part = repair_plan.plan_repairs(crews=2, budget_eur=150_000, priority_data=two_units)
    assert p_part["totals"]["integrated_harm_days"] == 4.0
    assert p_part["totals"]["single_crew_integrated_harm_days"] == 4.0
    assert p_part["totals"]["resilience_gain_pct"] == 0.0
    assert p_part["totals"]["residual_unfunded_harm_share"] == 0.5

    # Empty catalogue and zero-budget edge cases.
    empty = repair_plan.plan_repairs(crews=2, priority_data={"region_key": "empty", "units": []})
    assert empty["totals"]["integrated_harm_days"] == 0.0
    assert empty["totals"]["single_crew_integrated_harm_days"] == 0.0
    assert empty["totals"]["resilience_gain_pct"] == 0.0
    assert empty["totals"]["residual_unfunded_harm_share"] == 0.0

    zero_budget = repair_plan.plan_repairs(region="gabrovo", crews=2, budget_eur=0)
    assert zero_budget["totals"]["funded_units"] == 0
    assert zero_budget["totals"]["integrated_harm_days"] == 0.0
    assert zero_budget["totals"]["resilience_gain_pct"] == 0.0
    assert zero_budget["totals"]["residual_unfunded_harm_share"] == 1.0

    # Real Gabrovo network: 3 crews cuts Bruneau loss triangle by > 50%; budget cap leaves unfunded share > 0.
    gab1 = repair_plan.plan_repairs(region="gabrovo", crews=1)
    gab3 = repair_plan.plan_repairs(region="gabrovo", crews=3)
    assert gab1["totals"]["resilience_gain_pct"] == 0.0
    assert gab3["totals"]["single_crew_integrated_harm_days"] == gab1["totals"]["integrated_harm_days"]
    assert gab3["totals"]["integrated_harm_days"] < gab1["totals"]["integrated_harm_days"]
    assert gab3["totals"]["resilience_gain_pct"] > 50.0
    assert gab3["totals"]["residual_unfunded_harm_share"] == 0.0

    gab_bud = repair_plan.plan_repairs(region="gabrovo", crews=2, budget_eur=2_000_000)
    assert gab_bud["totals"]["residual_unfunded_harm_share"] > 0.0
    assert gab_bud["totals"]["integrated_harm_days"] < gab_bud["totals"]["single_crew_integrated_harm_days"]

    # HTTP route exposes Bruneau metrics cleanly.
    api = client.post("/v1/repair/plan", json={"region": "gabrovo", "crews": 3, "budget_eur": 2_000_000})
    assert api.status_code == 200
    totals = api.json()["totals"]
    for key in (
        "integrated_harm_days",
        "single_crew_integrated_harm_days",
        "resilience_gain_pct",
        "residual_unfunded_harm_share",
    ):
        assert key in totals
