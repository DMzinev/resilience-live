"""Unit and acceptance tests for WP1-WP4: HazardFootprint, flood/fire adapters, assumptions, and costs.py."""
from __future__ import annotations

import heapq
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from app import assumptions, costs, network
from app.hazard_adapters import fire, flood
from app.hazard_adapters.base import match_network_to_geometry

ROOT = Path(__file__).resolve().parent.parent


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


def test_acceptance_1_s1_bridge_closure_matches_independent_recompute():
    net = network.load()
    fp = flood.from_closures(net, ["X045"], event_id="S1-X045", duration_hours=24.0)
    res = costs.evaluate(net, fp, hours=24.0, journeys=2000, occupancy=1.5)

    # C1 and C3 must be split and never summed
    assert "detour_delay" in res["headline"]
    assert "isolation_exposure" in res["headline"]
    assert "person_hours_p50" not in res["headline"]

    tiers = res["components"]["C2_access_loss"]["tiers"]
    # All three service tiers must be populated in burgas_south.json (WP3)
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


def test_acceptance_2_seeded_monte_carlo_reproducible_and_varies_both_c1_and_c3():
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
    assert res["components"]["C1_detour_delay"]["label"] == "Modelled" or res["components"]["C1_detour_delay"]["person_hours"] == 0

    # With closed edges and missing journeys/hours -> C1 is strictly Unknown
    fp_x = flood.from_closures(net, ["X027"], duration_hours=None)
    res_x = costs.evaluate(net, fp_x, hours=None, journeys=None)
    assert res_x["components"]["C1_detour_delay"]["person_hours"] is None
    assert res_x["components"]["C1_detour_delay"]["label"] == "Unknown"
    assert res_x["data_gaps"]


def test_acceptance_5_s2_emsr738_end_to_end_and_no_overlap_on_burgas():
    emsr_payload = json.loads((ROOT / "data" / "replay" / "emsr738_fire.json").read_text(encoding="utf-8"))

    # 1) Against burgas_south.json -> honest no_overlap
    net_bs = network.load()
    fp_bs = fire.from_replay(net_bs, emsr_payload)
    assert fp_bs.closed_edges == []
    assert any("no_overlap" in n for n in fp_bs.notes)

    # 2) Against Geofabrik emsr738_yambol_burgas.json -> real end-to-end multi-hazard result
    net_emsr = network.load_region("emsr738")
    fp_emsr = fire.from_replay(net_emsr, emsr_payload)
    assert len(fp_emsr.closed_edges) > 0
    assert fp_emsr.to_dict()["has_overlap"] is True

    res = costs.evaluate(net_emsr, fp_emsr, traffic_mode="road_class_default")
    assert res["closed_edge_count"] == len(fp_emsr.closed_edges)
    assert res["components"]["C3_isolation"]["people_isolated"] > 0
    assert res["components"]["C4_service_outage"]["facilities_closed"] >= 1
    assert res["components"]["C5_displacement"]["places_affected"] >= 1
    # Missing OSM population tags in Yambol villages must be flagged in data_gaps
    assert any("OSM population tags" in g for g in res["data_gaps"])


def test_s1_road_completeness_sensitivity_tracks_vs_unclassified():
    net_bs = network.load()
    net_all = network.load(ROOT / "data" / "burgas_south_all_roads.json")
    target_ways = {net_bs.edges[ei]["way"] for cid in ("X045", "X027") for ei in net_bs.crossings[cid]["edges"]}
    all_edges = frozenset(i for i, e in enumerate(net_all.edges) if e["way"] in target_ways)
    res_base = costs.evaluate(net_bs, flood.from_closures(net_bs, ["X045", "X027"], duration_hours=48.0), hours=48.0, journeys=2500, occupancy=1.5)
    res_all = costs.evaluate(net_all, closed_edges=all_edges, hours=48.0, journeys=2500, occupancy=1.5)
    assert res_base["components"]["C3_isolation"]["people_isolated"] == 2415
    assert res_all["components"]["C3_isolation"]["people_isolated"] == 0
    assert res_all["components"]["C1_detour_delay"]["max_detour_min"] < res_base["components"]["C1_detour_delay"]["max_detour_min"]


def test_exact_segment_intersection_when_no_vertex_inside_polygon():
    # Straight 2-vertex road from lon 27.00 to lon 27.10 at lat 42.00 (midpoint 27.05)
    # Polygon covers lon 27.01..27.04, lat 41.97..42.03 (>3 km N/S of road):
    # NO road vertex/midpoint is inside polygon, and NO polygon vertex is within 500 m of road!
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
