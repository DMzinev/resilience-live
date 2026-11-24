"""Unit and acceptance tests for WP1-WP4: HazardFootprint, flood/fire adapters, assumptions, and costs.py."""
from __future__ import annotations

import hashlib
import heapq
import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import assumptions, costs, network
from app.hazard_adapters import fire, flood
from app.hazard_adapters.base import match_network_to_geometry

ROOT = Path(__file__).resolve().parent.parent
ORIGINAL_BURGAS_SOUTH_GRAPH_SHA256 = "5b0bac00535a4dd8c695b19463edce096e01c540c11683211e064f5d4d86c1d0"


def _independent_dijkstra(net, source_nodes: list[int], closed_edges: frozenset[int]) -> dict[int, float]:
    """Independent shortest-path computation to cross-check network/costs routing (Acceptance Test 1)."""
    adj: list[list[tuple[int, float]]] = [[] for _ in net.nodes]
    for ei, e in enumerate(net.edges):
        if ei in closed_edges:
            continue
        adj[e["b"]].append((e["a"], e["min"]))
        if not e["oneway"]:
            adj[e["a"]].append((e["b"], e["min"]))
    best = {s: 0.0 for s in source_nodes}
    pq = [(0.0, s) for s in source_nodes]
    heapq.heapify(pq)
    while pq:
        d, u = heapq.heappop(pq)
        if d > best.get(u, math.inf):
            continue
        for v, w in adj[u]:
            nd = d + w
            if nd < best.get(v, math.inf):
                best[v] = nd
                heapq.heappush(pq, (nd, v))
    return best


def test_burgas_south_enrichment_leaves_existing_nodes_and_edges_unchanged():
    """Item (10): Prove service-tier enrichment left original 3c04239 graph/crossings/places/hospitals byte-identical."""
    data = json.loads((ROOT / "data" / "burgas_south.json").read_text(encoding="utf-8"))
    keys = ("schema", "region", "bbox", "built_at", "source", "speeds_kmh", "nodes", "edges", "places", "hospitals", "crossings")
    digest = hashlib.sha256(
        json.dumps({k: data[k] for k in keys}, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    assert digest == ORIGINAL_BURGAS_SOUTH_GRAPH_SHA256
    assert len(data["nodes"]) == 1854
    assert len(data["edges"]) == 2219
    assert len(data["crossings"]) == 74
    assert len(data["services"]) > 0


def test_acceptance_1_s1_bridge_closure_matches_independent_recompute_and_splits_c1_c3():
    """Acceptance Test 1 + Item (11): Fails immediately if C1 detour and C3 isolation are summed again."""
    net = network.load()
    fp = flood.from_closures(net, ["X045"], event_id="S1-X045", duration_hours=24.0)
    res = costs.evaluate(net, fp, hours=24.0, journeys=2000, occupancy=1.5)

    # Strict separation: C1 and C3 must never be summed in headline
    assert "detour_delay" in res["headline"]
    assert "isolation_exposure" in res["headline"]
    assert "person_hours_p50" not in res["headline"]
    assert "assumption-sensitivity range" in res["headline"]["label"].lower()
    assert res["headline"]["detour_delay"]["p50"] == res["components"]["C1_detour_delay"]["p50"]
    assert res["headline"]["isolation_exposure"]["person_hours_p50"] == res["components"]["C3_isolation"]["p50"]
    assert res["headline"]["detour_delay"]["base"] == res["components"]["C1_detour_delay"]["person_hours"]
    assert res["headline"]["isolation_exposure"]["person_hours_base"] == res["components"]["C3_isolation"]["person_hours"]

    tiers = res["components"]["C2_access_loss"]["tiers"]
    for tier_key in ("life_critical", "essential", "community"):
        assert tiers[tier_key]["status"] == "modelled"
        assert tiers[tier_key]["facility_count"] > 0

    t1 = tiers["life_critical"]
    assert t1["people_isolated"] > 0

    hosp_nodes = [f["node"] for f in net.data["services"] if f["tier"] == "life_critical"]
    base = _independent_dijkstra(net, hosp_nodes, frozenset())
    scen = _independent_dijkstra(net, hosp_nodes, fp.closed_edge_indices())
    expected_iso = sum(p["population"] or 0 for p in net.data["places"] if p["node"] in base and p["node"] not in scen)
    expected_lost = sum(
        p["population"] or 0
        for p in net.data["places"]
        if (base.get(p["node"], math.inf) <= 30.0) and (scen.get(p["node"], math.inf) > 30.0)
    )
    assert t1["people_isolated"] == expected_iso
    assert t1["people_losing_access"] == expected_lost


def test_acceptance_2_seeded_monte_carlo_reproducible_and_symmetric_around_base():
    net = network.load()
    fp = flood.from_closures(net, ["X045", "X027"], event_id="S1-BOTH", duration_hours=48.0)
    run1 = costs.evaluate(net, fp, hours=48.0, journeys=2500, occupancy=1.5, seed=42, draws=250)
    run2 = costs.evaluate(net, fp, hours=48.0, journeys=2500, occupancy=1.5, seed=42, draws=250)
    assert run1["headline"] == run2["headline"]
    assert run1["components"]["C1_detour_delay"] == run2["components"]["C1_detour_delay"]
    assert run1["components"]["C3_isolation"] == run2["components"]["C3_isolation"]

    c1 = run1["components"]["C1_detour_delay"]
    c3 = run1["components"]["C3_isolation"]
    assert c1["p10"] < c1["p50"] < c1["p90"]
    assert c3["people_p10"] < c3["people_p50"] < c3["people_p90"]
    assert c3["p10"] < c3["p50"] < c3["p90"]
    # With symmetric bands around 1.0, median P50 must stay within 5% of base point estimate
    assert abs(c3["p50"] - c3["person_hours"]) / c3["person_hours"] < 0.05


def test_acceptance_3_missing_inputs_reported_unknown_never_safe_or_zero():
    net = network.load()
    empty_fire = fire.from_geojson(net, None, event_id="missing-fire", duration_hours=None)
    assert empty_fire.data_gaps
    assert any("unknown" in n.lower() for n in empty_fire.notes)

    empty_flood = flood.from_geojson(net, None, event_id="missing-flood", duration_hours=None)
    assert empty_flood.data_gaps

    res = costs.evaluate(net, empty_fire, hours=None, journeys=None)
    assert res["headline"]["detour_delay"]["p50"] is None
    assert res["headline"]["isolation_exposure"]["person_hours_p50"] is None

    fp_x = flood.from_closures(net, ["X027"], duration_hours=None)
    res_x = costs.evaluate(net, fp_x, hours=None, journeys=None)
    assert res_x["components"]["C1_detour_delay"]["person_hours"] is None
    assert res_x["components"]["C1_detour_delay"]["label"] == "Unknown"
    assert res_x["data_gaps"]


def test_missing_service_tiers_are_unknown_not_zero():
    base = network.load()
    without_life_critical = network.Network({
        **base.data,
        "hospitals": [],
        "services": [s for s in base.data["services"] if s["tier"] != "life_critical"],
    })
    fp = flood.from_closures(without_life_critical, ["X045"], duration_hours=24.0)
    result = costs.evaluate(without_life_critical, fp, journeys=1000, draws=20)
    c2 = result["components"]["C2_access_loss"]
    c3 = result["components"]["C3_isolation"]
    assert c2["life_critical_people"] is None
    assert c2["p10"] is None and c2["p50"] is None and c2["p90"] is None
    assert c2["weighted_people"] is not None and c2["label"] == "Partial (modelled)"
    assert c3["people_isolated"] is None and c3["person_hours"] is None
    assert c3["people_p50"] is None and c3["p50"] is None
    assert c3["unknown_population_settlements"] == []
    assert c3["label"] == "Unknown"
    assert result["components"]["C4_service_outage"]["p50"] is not None
    assert result["components"]["C5_displacement"]["p50"] is not None

    without_services = network.Network({**base.data, "hospitals": [], "services": []})
    result = costs.evaluate(without_services, hours=24, journeys=1000, draws=20)
    c2 = result["components"]["C2_access_loss"]
    assert c2["weighted_people"] is None and c2["label"] == "Unknown"


def test_unknown_traffic_does_not_disable_other_sensitivity_ranges():
    net = network.load()
    fp = flood.from_closures(net, ["X045"], duration_hours=24.0)
    result = costs.evaluate(net, fp, crossing_traffic={"X027": 2500}, draws=30)
    components = result["components"]
    assert components["C1_detour_delay"]["person_hours"] is None
    assert components["C1_detour_delay"]["p50"] is None
    for key in ("C2_access_loss", "C3_isolation", "C4_service_outage", "C5_displacement"):
        assert components[key]["p50"] is not None


def test_unknown_duration_keeps_population_sensitivity_but_not_time_ranges():
    net = network.load()
    fp = flood.from_closures(net, ["X045"], duration_hours=None)
    components = costs.evaluate(net, fp, journeys=1000, draws=30)["components"]
    assert components["C2_access_loss"]["p50"] is not None
    assert components["C3_isolation"]["people_p50"] is not None
    for key in ("C1_detour_delay", "C3_isolation", "C4_service_outage", "C5_displacement"):
        assert components[key]["p50"] is None


def test_missing_population_is_explicit_in_access_isolation_and_footprint():
    base = network.load()
    places = [
        {**place, "population": None} if place["name"] == "Sinemorets" else dict(place)
        for place in base.data["places"]
    ]
    net = network.Network({**base.data, "places": places})
    fp = flood.from_closures(net, ["X045"], duration_hours=24)
    fp.displaced_places = [next(p for p in places if p["name"] == "Sinemorets")]
    res = costs.evaluate(net, fp, journeys=1000, draws=30)
    c2 = res["components"]["C2_access_loss"]
    c3 = res["components"]["C3_isolation"]
    c5 = res["components"]["C5_displacement"]
    assert "Sinemorets" in c2["tiers"]["life_critical"]["unknown_access_population_settlements"]
    assert c2["life_critical_partial"] and c2["sensitivity_partial"]
    assert c2["label"] == "Partial (modelled)"
    assert c3["unknown_population_settlements"] == ["Sinemorets"]
    assert c3["label"] == "Partial (modelled)"
    assert c5["population_displaced"] == 0 and c5["unknown_population_places"] == ["Sinemorets"]
    assert c5["label"] == "Partial (modelled)" and "not verified displacement" in c5["note"]
    assert any("C2 sensitivity excludes population" in gap for gap in res["data_gaps"])

    no_closure = costs.evaluate(net, hours=24, journeys=1000, draws=30)
    assert not no_closure["components"]["C2_access_loss"]["life_critical_partial"]
    assert not no_closure["components"]["C2_access_loss"]["sensitivity_partial"]

    sensitivity_only = costs.evaluate(net, fp, journeys=1000, thresholds={"life_critical": 20}, draws=30)
    c2_sensitivity = sensitivity_only["components"]["C2_access_loss"]
    assert not c2_sensitivity["life_critical_partial"] and c2_sensitivity["sensitivity_partial"]
    assert "Sinemorets" in c2_sensitivity["tiers"]["life_critical"]["sensitivity_unknown_population_settlements"]
    assert not costs.evaluate(net, fp, journeys=1000, thresholds={"life_critical": 20}, draws=0)["components"]["C2_access_loss"]["sensitivity_partial"]
    costs.evaluate(net, fp, journeys=1000, thresholds={"life_critical": 0}, draws=1)


def test_small_service_delay_crossing_access_threshold_has_settlement_explanation():
    facilities = [
        {"name": "Near care", "node": 1, "lat": 42, "lon": 27.01, "tier": "life_critical"},
        {"name": "Other care", "node": 2, "lat": 42, "lon": 27.02, "tier": "life_critical"},
    ]
    net = network.Network({
        "region": "threshold-case",
        "nodes": [[42, 27], [42, 27.01], [42, 27.02]],
        "edges": [
            {"a": 0, "b": 1, "min": 29.9, "oneway": False, "road": "A"},
            {"a": 0, "b": 2, "min": 30.1, "oneway": False, "road": "B"},
        ],
        "crossings": [], "hospitals": [], "services": facilities,
        "places": [{"name": "Village", "node": 0, "population": 50}],
    })
    fp = flood.from_closures(net, [], duration_hours=24)
    fp.closed_facilities = [facilities[0]]
    result = costs.evaluate(net, fp, journeys=1000, draws=0)
    assert result["components"]["C2_access_loss"]["life_critical_people"] == 50
    row = result["top_settlements"][0]
    assert row["name"] == "Village" and row["loses_access"]
    assert row["status"] == "detour" and row["delta_min"] == 0.2
    assert row["service_after_name"] == "Other care"
    assert row["hospital_after_min"] == row["service_after_min"] == 30.1
    assert result["components"]["C2_access_loss"]["tiers"]["life_critical"]["threshold_crossings"] == [{
        "name": "Village", "population": 50, "status": "detour", "before_min": 29.9, "after_min": 30.1,
        "delta_min": 0.2, "after_facility": "Other care",
    }]


def test_non_life_critical_threshold_crossing_is_listed_and_reaches_review_checklist():
    from app import review

    facilities = [
        {"name": "Clinic", "node": 3, "lat": 42, "lon": 27.03, "tier": "life_critical"},
        {"name": "Near shop", "node": 1, "lat": 42, "lon": 27.01, "tier": "essential"},
        {"name": "Far shop", "node": 2, "lat": 42, "lon": 27.02, "tier": "essential"},
    ]
    net = network.Network({
        "region": "essential-threshold-case",
        "nodes": [[42, 27], [42, 27.01], [42, 27.02], [42, 27.03]],
        "edges": [
            {"a": 0, "b": 1, "min": 44.8, "oneway": False, "road": "A"},
            {"a": 0, "b": 2, "min": 45.3, "oneway": False, "road": "B"},
            {"a": 0, "b": 3, "min": 10.0, "oneway": False, "road": "C"},
        ],
        "crossings": [], "hospitals": [], "services": facilities,
        "places": [{"name": "Village", "node": 0, "population": 80}],
    })
    fp = flood.from_closures(net, [], duration_hours=24)
    fp.closed_facilities = [facilities[1]]
    result = costs.evaluate(net, fp, journeys=1000, draws=0)
    tiers = result["components"]["C2_access_loss"]["tiers"]
    assert result["top_settlements"] == [] and tiers["life_critical"]["threshold_crossings"] == []
    assert tiers["community"]["threshold_crossings"] is None  # no mapped facilities: unknown, not an empty list
    assert tiers["essential"]["people_losing_access"] == 80
    assert tiers["essential"]["threshold_crossings"] == [{
        "name": "Village", "population": 80, "status": "detour", "before_min": 44.8, "after_min": 45.3,
        "delta_min": 0.5, "after_facility": "Far shop",
    }]

    checklist = review.review_checklist("scenario", result)
    item = next(i for i in checklist["items"] if i["id"] == "threshold_crossings")
    assert checklist["smallest_threshold_crossing"]["tier"] == "essential"
    assert "Village (Essential, 45-minute threshold): 44.8 to 45.3 min (+0.5)" in item["check_en"]
    assert "Village (основни, праг 45 мин)" in item["check_bg"]
    assert item["evidence"] == "$.components.C2_access_loss.tiers"


def test_acceptance_5_s2_emsr738_end_to_end_with_nsi_2021_and_cems_duration():
    emsr_payload = json.loads((ROOT / "data" / "replay" / "emsr738_fire.json").read_text(encoding="utf-8"))
    assert emsr_payload["duration_hours"] == 72.0
    assert emsr_payload["p10_hours"] == 24.0
    assert emsr_payload["p90_hours"] == 192.0

    # 1) Against burgas_south.json -> honest no_overlap
    net_bs = network.load()
    fp_bs = fire.from_replay(net_bs, emsr_payload)
    assert fp_bs.closed_edges == []
    assert any("no_overlap" in n for n in fp_bs.notes)

    # 2) Against Geofabrik emsr738_yambol_burgas.json -> NSI 2021 populated end-to-end S2 result
    net_emsr = network.load_region("emsr738")
    fp_emsr = fire.from_replay(net_emsr, emsr_payload)
    assert len(fp_emsr.closed_edges) > 0
    assert fp_emsr.to_dict()["has_overlap"] is True

    res = costs.evaluate(net_emsr, fp_emsr, traffic_mode="road_class_default")
    assert res["closed_edge_count"] == len(fp_emsr.closed_edges)
    # Golyam Dervent (104) + 6 NSI-2021-matched Bolyarovo villages (448) = 552
    assert res["components"]["C3_isolation"]["people_isolated"] == 552
    assert res["components"]["C3_isolation"]["unknown_population_settlements"] == []
    assert res["components"]["C4_service_outage"]["facilities_closed"] == 3
    assert res["components"]["C5_displacement"]["population_displaced"] == 344
    assert "through-traffic not modelled" in res["data_gaps"]
    assert any("OD shares are assumed, not observed" in gap for gap in res["data_gaps"])


def test_s1_three_road_bounds_including_rezovo():
    net_bs = network.load()
    target_ways = {net_bs.edges[ei]["way"] for cid in ("X045", "X027") for ei in net_bs.crossings[cid]["edges"]}

    n_rez = network.load_region("burgas_south_rezovo")
    n_4x4 = network.load_region("burgas_south_4x4_tracks")
    n_all = network.load_region("burgas_south_all_roads")

    r_upper = costs.evaluate(n_rez, closed_edges=frozenset(i for i, e in enumerate(n_rez.edges) if e["way"] in target_ways), hours=48.0, journeys=2500, occupancy=1.5)
    r_4x4 = costs.evaluate(n_4x4, closed_edges=frozenset(i for i, e in enumerate(n_4x4.edges) if e["way"] in target_ways), hours=48.0, journeys=2500, occupancy=1.5)
    r_lower = costs.evaluate(n_all, closed_edges=frozenset(i for i, e in enumerate(n_all.edges) if e["way"] in target_ways), hours=48.0, journeys=2500, occupancy=1.5)

    assert "Rezovo" in r_upper["components"]["C3_isolation"]["disconnected_settlements"]
    assert r_upper["components"]["C3_isolation"]["people_isolated"] == 2485
    assert r_4x4["components"]["C3_isolation"]["people_isolated"] == 0
    assert r_4x4["components"]["C2_access_loss"]["life_critical_people"] > 0
    assert r_lower["components"]["C3_isolation"]["people_isolated"] == 0
    assert r_lower["components"]["C1_detour_delay"]["max_detour_min"] < r_4x4["components"]["C1_detour_delay"]["max_detour_min"] < r_upper["components"]["C1_detour_delay"]["max_detour_min"]


def test_exact_segment_intersection_when_no_vertex_inside_polygon():
    fake_net = SimpleNamespace(
        nodes=[[42.0, 27.0], [42.0, 27.10]],
        edges=[{"a": 0, "b": 1, "road": "test", "shape": [[42.0, 27.0], [42.0, 27.10]]}],
        crossings={},
        data={"places": [], "hospitals": [], "services": []},
    )
    poly = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[27.01, 41.97], [27.04, 41.97], [27.04, 42.03], [27.01, 42.03], [27.01, 41.97]]],
            },
        }],
    }
    closed, _, _, _ = match_network_to_geometry(fake_net, poly, buffer_m=500.0)
    assert len(closed) == 1 and closed[0].edge_index == 0


def test_assumptions_report_and_c6_optional():
    report = assumptions.assumptions_report({"seasonal_multiplier": 2.5})
    names = {r["name"] for r in report}
    for required in (
        "service_tier.life_critical.threshold_min",
        "hazard.fire.buffer_m",
        "demand.settlement_population_source",
        "demand.seasonal_multiplier",
        "uncertainty.population_factor_bounds",
        "uncertainty.monte_carlo_seed",
    ):
        assert required in names

    net = network.load()
    fp = flood.from_closures(net, ["X027"], duration_hours=24.0)
    without_vot = costs.evaluate(net, fp, journeys=1000, occupancy=1.5)
    assert without_vot["components"]["C6_economic_activity"] is None

    with_vot = costs.evaluate(net, fp, journeys=1000, occupancy=1.5, value_of_time=12.0)
    assert with_vot["components"]["C6_economic_activity"]["eur_p50"] > 0


def test_opportunity_cost_and_delay_comparison():
    base = costs.compare_repair_options()
    opts = {o["option"]: o for o in base["options"]}

    assert opts[0]["total_indirect_eur"] == 1469700
    assert opts[1]["hospital_cut_days"] == 9
    assert opts[1]["total_indirect_eur"] == 937200
    assert opts[2]["hospital_cut_days"] == 6
    assert opts[2]["total_indirect_eur"] == 1246050
    assert opts[2]["opportunity_cost"]["sacrificed_detour_person_hours"] == 42600
    assert opts[3]["hospital_cut_days"] == 1
    assert opts[3]["avoided_c3_pct"] == 89
    assert opts[3]["total_indirect_eur"] == 584913
    assert opts[3]["saved_vs_opt1_eur"] == 352287
    assert opts[3]["saved_vs_opt2_eur"] == 661137

    delay = base["cost_of_delay"]
    assert delay["road_a_24h"]["detour_person_hours"] == 7100
    assert delay["road_a_24h"]["eur_per_day"] == 88750
    assert delay["road_b_cut_24h"]["isolation_person_hours"] == 59640
    assert delay["road_b_cut_24h"]["eur_per_day"] == 74550
    assert delay["road_b_bypass_24h"]["detour_person_hours"] == 1381
    assert delay["road_b_bypass_24h"]["eur_per_day"] == 17263

    peak = costs.compare_repair_options(seasonal_multiplier=2.5)
    assert peak["parameters"]["scaled_isolated_population_b"] == 6213
    assert peak["cost_of_delay"]["road_b_cut_24h"]["eur_per_day"] == round(6213 * 30.0)
    assert any(a["name"] == "economic.default_value_of_time_eur" for a in peak["assumptions"])
    assert any(a["name"] == "economic.default_daily_isolation_cost_eur" for a in peak["assumptions"])

    assert "move_symbol" not in opts[3]
    assert "brilliance_summary" not in base
    assert opts[1]["science_indirect_breakdown"]["astar_extra_vehicle_km"] == 797250
    assert opts[2]["science_indirect_breakdown"]["astar_extra_vehicle_km"] == 2391750
    assert opts[3]["science_indirect_breakdown"]["astar_extra_vehicle_km"] == 1151829
    assert opts[1]["science_indirect_breakdown"]["comprehensive_indirect_eur"] == 1352903
    assert opts[2]["science_indirect_breakdown"]["comprehensive_indirect_eur"] == 2075680
    assert opts[3]["science_indirect_breakdown"]["comprehensive_indirect_eur"] == 946886
    assert opts[3]["co2_saved_vs_opt2_tonnes"] == 210.79


def test_conditional_verdict_and_no_hardcoded_recommendation():
    default = costs.compare_repair_options()
    default_opts = {o["option"]: o for o in default["options"]}
    assert default["case_study"]["id"] == "tsarevo_s1_x027_x045"
    assert default["case_study"]["frozen_inputs"]["road_a_detour_min"] == 113.6
    assert default["comparison"]["objective"] == "lowest_comprehensive_indirect_eur"
    assert default["comparison"]["status"] == "conditional_comparison"
    assert default["comparison"]["lower_cost_code"] == "bypass_b_then_a"
    assert default["comparison"]["lower_cost_option"] == 3
    assert default_opts[3]["is_lower_cost"] is True
    assert "Lower modelled cost under these assumptions" in default_opts[3]["verdict_en"]
    assert "Recommended" not in str(default)
    sw = default["comparison"].get("switching_isolation_eur_per_person_day_opt1_vs_opt3")
    assert sw is not None and 9.0 < sw < 10.0

    iso0 = costs.compare_repair_options(daily_isolation_eur_per_person=0)
    opts0 = {o["option"]: o for o in iso0["options"]}
    assert iso0["comparison"]["status"] == "conditional_comparison"
    assert iso0["comparison"]["lower_cost_code"] == "first_a"
    assert iso0["comparison"]["lower_cost_option"] == 1
    assert opts0[1]["is_lower_cost"] is True
    assert opts0[3]["is_lower_cost"] is False
    assert "Recommended" not in opts0[3]["verdict"]
    assert opts0[1]["science_indirect_breakdown"]["comprehensive_indirect_eur"] < opts0[3]["science_indirect_breakdown"]["comprehensive_indirect_eur"]

    tie = costs.compare_repair_options(journeys_a=0, daily_isolation_eur_per_person=0, emergency_logistics_eur_per_person_day=0)
    assert tie["comparison"]["status"] == "tie"
    assert tie["comparison"]["lower_cost_option"] is None
    assert tie["comparison"]["lower_cost_code"] is None
    assert all(not o["is_lower_cost"] for o in tie["options"])

    missing = costs.compare_repair_options(journeys_a=None)
    assert missing["comparison"]["status"] == "insufficient_data"
    assert missing["comparison"]["lower_cost_option"] is None
    assert missing["comparison"]["lower_cost_code"] is None
    assert missing["data_gaps"]
    assert missing["options"][3]["science_indirect_breakdown"]["comprehensive_indirect_eur"] is None

    app_js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "Recommended" not in app_js
    assert "Оптимален" not in app_js
    assert "/v1/costs/compare" in app_js


def test_blocked_trips_and_detour_truncation():
    from app.agent import analyst

    net = network.load()
    # 1. Severed route: X024 + X055 -> C1 = 0 with explicit blocked-demand indicator
    fp_sev = flood.from_closures(net, ["X024", "X055"], event_id="S1-SEV", duration_hours=24.0)
    res_sev = costs.evaluate(net, fp_sev, hours=24.0, journeys=2500, occupancy=1.5, draws=0)
    c1_sev = res_sev["components"]["C1_detour_delay"]
    assert c1_sev["status"] == "severed_no_detour"
    assert c1_sev["person_hours"] == 0
    assert c1_sev["blocked_journeys_per_day"] == 2500
    assert c1_sev["blocked_journeys_basis"] == "all supplied journeys (proxy)"
    assert c1_sev["unserved_demand"] == "total"
    assert "no detours were taken" in c1_sev["note"].lower()
    assert "origin-destination" in c1_sev["note"].lower()
    assert res_sev["headline"]["detour_delay"]["blocked_journeys_per_day"] == 2500
    assert res_sev["headline"]["detour_delay"]["unserved_demand"] == "total"

    brief_sev = analyst.explain_scenario(net=net, crossings=["X024", "X055"], hours=24.0, journeys=2500, occupancy=1.5, use_cache=False)
    assert "severed" in brief_sev["narrative"].lower()
    assert "no detours were taken" in brief_sev["narrative"].lower()

    # 2. Reroutable single crossing: X024 alone -> proxy 1,894 p-h preserved; OD is 0 (no place-to-place path)
    fp_ok = flood.from_closures(net, ["X024"], event_id="S1-X024", duration_hours=24.0)
    res_ok = costs.evaluate(net, fp_ok, hours=24.0, journeys=2500, occupancy=1.5, draws=0)
    c1_ok = res_ok["components"]["C1_detour_delay"]
    assert c1_ok["proxy_person_hours"] == 1894
    assert c1_ok["person_hours"] == 0
    assert c1_ok["blocked_journeys_per_day"] == 0.0
    assert c1_ok["unserved_demand"] == "none"

    # 3. Closure set reaching >= 40 unique edge pairs triggers truncation data_gaps entry
    seen_pairs = set()
    chosen_edges = []
    for idx, e in enumerate(net.edges):
        pair = (min(e["a"], e["b"]), max(e["a"], e["b"]))
        if pair not in seen_pairs:
            seen_pairs.add(pair)
            chosen_edges.append(idx)
        if len(chosen_edges) == 42:
            break
    closed_42 = frozenset(chosen_edges)
    dm = net.detour_metrics(closed_42)
    assert dm["truncated"] is True
    assert dm["evaluated_edge_pairs"] == 40
    res_trunc = costs.evaluate(net, closed_edges=closed_42, hours=24.0, journeys=2500, occupancy=1.5, draws=0)
    assert "detour_search_truncated_at_40_pairs" in res_trunc["data_gaps"]
    assert res_trunc["components"]["C1_detour_delay"]["unserved_demand"] == "unknown"


def test_mixed_severed_and_reroutable_closures():
    net = network.load()
    for crossings in (["X027", "X045"], ["X024", "X055", "X027"]):
        fp = flood.from_closures(net, crossings, event_id="+".join(crossings), duration_hours=24.0)
        res = costs.evaluate(net, fp, hours=24.0, journeys=2500, occupancy=1.5, draws=0)
        c1 = res["components"]["C1_detour_delay"]
        assert c1["unserved_demand"] == "partial"
        assert c1["blocked_journeys_per_day"] != 0
        assert res["headline"]["detour_delay"]["unserved_demand"] == "partial"

    fp_s1 = flood.from_closures(net, ["X027", "X045"], event_id="S1-mix", duration_hours=24.0)
    res_s1 = costs.evaluate(net, fp_s1, hours=24.0, journeys=2500, occupancy=1.5, draws=0)
    assert res_s1["components"]["C1_detour_delay"]["blocked_journeys_per_day"] > 0

    fp_x045 = flood.from_closures(net, ["X045"], event_id="X045", duration_hours=24.0)
    res_x045 = costs.evaluate(net, fp_x045, hours=24.0, journeys=2500, occupancy=1.5, draws=0)
    c1_x045 = res_x045["components"]["C1_detour_delay"]
    assert c1_x045["unserved_demand"] == "total"
    assert 0 < c1_x045["blocked_journeys_per_day"] < 2500
    assert "not observed" in c1_x045["blocked_journeys_basis"]

    res_x045_ct = costs.evaluate(net, fp_x045, hours=24.0, crossing_traffic={"X045": 2500}, occupancy=1.5, draws=0)
    c1_x045_ct = res_x045_ct["components"]["C1_detour_delay"]
    assert c1_x045_ct["unserved_demand"] == "total"
    assert abs(c1_x045_ct["blocked_journeys_per_day"] - 2500.0) < 1e-6
    assert c1_x045_ct["traffic_input_source"] == "crossing_traffic"


def test_option3_short_label_uses_computed_avoided_c3_pct():
    res = costs.compare_repair_options(bypass_days_b=4.0)
    opt3 = next(o for o in res["options"] if o["option"] == 3)
    assert opt3["avoided_c3_pct"] == 56
    assert "56" in opt3["opportunity_cost"]["short_en"]
    assert "89" not in opt3["opportunity_cost"]["short_en"]
    assert "56" in opt3["opportunity_cost"]["short_bg"]
    assert "89" not in opt3["opportunity_cost"]["short_bg"]


def test_plain_banners_and_switching_vs_winner():
    res = costs.compare_repair_options(repair_days_a=10.0, repair_days_b=2.0, bypass_days_b=2.0)
    assert res["comparison"]["lower_cost_code"] == "first_b"
    sw_win = res["comparison"]["switching_vs_winner"]
    assert sw_win is not None and sw_win["winner_code"] == "first_b"
    for opt in res["options"]:
        opp = opt["opportunity_cost"]
        assert "<b>" not in (opp.get("banner_en") or "")
        assert "<b>" not in (opp.get("banner_bg") or "")


def test_s1_duration_uncertainty_cost_band():
    # EMSR738 carries p10=24h, hours=72h, p90=192h -> linear C3 band reported
    net_emsr = network.load_region("emsr738")
    emsr_payload = json.loads((ROOT / "data" / "replay" / "emsr738_fire.json").read_text(encoding="utf-8"))
    fp_emsr = fire.from_replay(net_emsr, emsr_payload)
    res = costs.evaluate(net_emsr, fp_emsr, traffic_mode="road_class_default", draws=0)
    band = res["duration_cost_band"]
    assert band is not None
    assert band["p10_hours"] == 24.0 and band["p50_hours"] == 72.0 and band["p90_hours"] == 192.0
    assert band["c3_person_hours"]["p10"] < band["c3_person_hours"]["p50"] < band["c3_person_hours"]["p90"]

    # When p10/p90 absent (manual hours), do not invent a band
    net_bs = network.load()
    res_manual = costs.evaluate(net_bs, closed_edges=net_bs.closed_edges(["X027"]), hours=24.0, journeys=2500, occupancy=1.5, draws=0)
    assert res_manual["duration_cost_band"] is None


def test_s2_matched_edges_report_distance_m():
    fake_net = SimpleNamespace(
        nodes=[[42.0, 27.0], [42.0, 27.01], [42.0014, 27.0], [42.0014, 27.01]],
        edges=[
            {"a": 0, "b": 1, "road": "1", "shape": [[42.0, 27.0], [42.0, 27.01]]},
            {"a": 2, "b": 3, "road": "2", "shape": [[42.0014, 27.0], [42.0014, 27.01]]},
        ],
        crossings={},
        data={"places": [], "hospitals": [], "services": []},
    )
    # Polygon covers edge 0 (lat 41.999..42.0002), while edge 1 sits ~133 m north (within 300 m buffer)
    poly = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[26.999, 41.999], [27.011, 41.999], [27.011, 42.0002], [26.999, 42.0002], [26.999, 41.999]]],
            },
        }],
    }
    closed, _, _, _ = match_network_to_geometry(fake_net, poly, buffer_m=300.0)
    by_idx = {ref.edge_index: ref.distance_m for ref in closed}
    assert by_idx[0] == 0.0
    assert 80.0 <= by_idx[1] <= 200.0


def test_isolation_cost_renamed_and_boundary_documented():
    res = costs.compare_repair_options()
    for opt in res["options"]:
        sb = opt["science_indirect_breakdown"]
        assert sb["isolation_cost_eur_assumed"] == opt["isolation_economic_eur"]
        assert "isolation_gdp_eur" not in sb

    app_js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "isolation_cost_eur_assumed" in app_js
    assert "isolation_gdp_eur" not in app_js


def _nx_digraph(net, closed_edges: frozenset[int]):
    nx = pytest.importorskip("networkx")
    g = nx.DiGraph()
    for i in range(len(net.nodes)):
        g.add_node(i)
    for ei, e in enumerate(net.edges):
        if ei in closed_edges:
            continue
        w = e["min"]
        a, b = e["a"], e["b"]
        if not g.has_edge(a, b) or w < g[a][b]["min"]:
            g.add_edge(a, b, min=w)
        if not e["oneway"]:
            if not g.has_edge(b, a) or w < g[b][a]["min"]:
                g.add_edge(b, a, min=w)
    return g


def test_networkx_independent_recompute_and_multi_assumption_backtest():
    import sys

    nx = pytest.importorskip("networkx")
    net = network.load()
    hosp_nodes = sorted({f["node"] for f in net.data["services"] if f["tier"] == "life_critical"})

    # 1. Acceptance test 1: networkx independent recomputation of hospital times & detours
    base_times = net.times(hosp_nodes, frozenset())
    g_base = _nx_digraph(net, frozenset())
    nx_base = nx.multi_source_dijkstra_path_length(g_base.reverse(copy=False), hosp_nodes, weight="min")
    for p in net.data["places"]:
        nd = p["node"]
        if nd in base_times:
            assert abs(nx_base[nd] - base_times[nd]) < 1e-9
        else:
            assert nd not in nx_base

    for crossings in (["X027"], ["X045"], ["X024"], ["X045", "X027"]):
        closed = net.closed_edges(crossings)
        scen_times = net.times(hosp_nodes, closed)
        g_scen = _nx_digraph(net, closed)
        nx_scen = nx.multi_source_dijkstra_path_length(g_scen.reverse(copy=False), hosp_nodes, weight="min")
        for p in net.data["places"]:
            nd = p["node"]
            if nd in scen_times:
                assert abs(nx_scen[nd] - scen_times[nd]) < 1e-9
            else:
                assert nd not in nx_scen

        # Compare detour calculations against networkx shortest_path_length
        dm = net.detour_metrics(closed)
        worst = None
        for ei in sorted(closed):
            e = net.edges[ei]
            dirs = [(e["a"], e["b"])] + ([] if e["oneway"] else [(e["b"], e["a"])])
            edge_worst = 0.0
            for a, b in dirs:
                try:
                    t = nx.shortest_path_length(g_scen, a, b, weight="min")
                    edge_worst = max(edge_worst, max(0.0, t - e["min"]))
                except nx.NetworkXNoPath:
                    edge_worst = None
                    break
            if edge_worst is not None:
                worst = edge_worst if worst is None else max(worst, edge_worst)
        assert dm["max_detour_min"] == (round(worst, 1) if worst is not None else None)
        if len(crossings) == 1:
            assert net.detour(crossings[0], closed) == dm["max_detour_min"]

    # 2. Backtest validation & multi-assumption sensitivity
    scripts_dir = str(ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import backtest as bt

    val = bt.compute_backtest_validation()
    assert val["s1_closed_edge_validation"]["precision"] == 1.0
    assert val["s1_closed_edge_validation"]["recall"] == 0.5
    assert "missing_datex_r01_full_closure_archive" in val["s1_closed_edge_validation"]["data_gaps"]
    assert val["s2_emsr738_validation"]["precision"] is None
    assert "ground_truth_closures_unavailable_for_emsr738" in val["s2_emsr738_validation"]["data_gaps"]

    sens_dims = {row["parameter"] for row in val["multi_assumption_sensitivity"]["compare_one_at_a_time"]}
    assert {"journeys_a", "occupancy", "daily_isolation_eur_per_person", "value_of_time_eur"} <= sens_dims
    scen_dims = {row["parameter"] for row in val["multi_assumption_sensitivity"]["scenario_one_at_a_time"]}
    assert {"journeys", "occupancy", "seasonal_multiplier"} <= scen_dims


def test_astar_matches_dijkstra_and_reports_extra_km():
    n_rez = network.load_region("burgas_south_rezovo")
    n_4x4 = network.load_region("burgas_south_4x4_tracks")
    n_bs = network.load()

    closed_a = n_rez.closed_edges(n_bs.map_crossings_by_way(n_rez, ["X027"]))
    m_a = n_rez.detour_metrics(closed_a)
    assert m_a["algorithm"] == "A*"
    assert m_a["max_detour_min"] == 113.6
    assert m_a["max_detour_km"] == 106.3
    ei_a = next(iter(closed_a))
    ea = n_rez.edges[ei_a]
    fwd_ab = n_rez.times([ea["a"]], closed_a, reverse=False)
    astar_ab = n_rez.astar_route(ea["a"], {ea["b"]}, closed_a)
    assert abs(astar_ab["minutes"] - fwd_ab[ea["b"]]) < 1e-9
    fwd_ba = n_rez.times([ea["b"]], closed_a, reverse=False)
    astar_ba = n_rez.astar_route(ea["b"], {ea["a"]}, closed_a)
    assert abs(astar_ba["minutes"] - fwd_ba[ea["a"]]) < 1e-9

    closed_b = n_4x4.closed_edges(n_bs.map_crossings_by_way(n_4x4, ["X045"]))
    m_b = n_4x4.detour_metrics(closed_b)
    assert m_b["max_detour_min"] == 21.1
    assert m_b["max_detour_km"] == 7.54
    assert m_b["astar_nodes_explored"] < len(n_4x4.nodes)
