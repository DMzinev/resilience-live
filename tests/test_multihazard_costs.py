"""Unit and acceptance tests for WP1-WP4: HazardFootprint, flood/fire adapters, assumptions, and costs.py."""
from __future__ import annotations

import heapq
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app import assumptions, costs, network
from app.hazard_adapters import fire, flood

ROOT = Path(__file__).resolve().parent.parent


def _independent_dijkstra(net, source_nodes: list[int], closed_edges: frozenset[int]) -> dict[int, float]:
    """Independent shortest-path computation to cross-check network/costs routing (Acceptance Test 1)."""
    adj: list[list[tuple[int, float]]] = [[] for _ in net.nodes]
    for ei, e in enumerate(net.edges):
        if ei in closed_edges:
            continue
        # Reverse graph from hospitals to settlements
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

    t1 = res["components"]["C2_access_loss"]["tiers"]["life_critical"]
    assert t1["people_isolated"] > 0 or t1["people_losing_access"] > 0

    # Independent Dijkstra cross-check
    hosp_nodes = [h["node"] for h in net.data["hospitals"]]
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


def test_acceptance_2_seeded_monte_carlo_reproducible():
    net = network.load()
    fp = flood.from_closures(net, ["X027"], event_id="S1-X027", duration_hours=48.0)
    run1 = costs.evaluate(net, fp, hours=48.0, journeys=2500, occupancy=1.5, seed=42, draws=250)
    run2 = costs.evaluate(net, fp, hours=48.0, journeys=2500, occupancy=1.5, seed=42, draws=250)
    assert run1["headline"] == run2["headline"]
    assert run1["components"]["C1_detour_delay"] == run2["components"]["C1_detour_delay"]
    assert run1["components"]["C3_isolation"] == run2["components"]["C3_isolation"]
    assert run1["headline"]["person_hours_p10"] <= run1["headline"]["person_hours_p50"] <= run1["headline"]["person_hours_p90"]


def test_acceptance_3_missing_inputs_reported_unknown_never_safe_or_zero():
    net = network.load()
    empty_fire = fire.from_geojson(net, None, event_id="missing-fire", duration_hours=None)
    assert empty_fire.data_gaps
    assert any("unknown" in n.lower() for n in empty_fire.notes)

    empty_flood = flood.from_geojson(net, None, event_id="missing-flood", duration_hours=None)
    assert empty_flood.data_gaps

    res = costs.evaluate(net, empty_fire, hours=None, journeys=None)
    assert res["headline"]["person_hours_p50"] is None
    assert res["components"]["C1_detour_delay"]["person_hours"] is None
    assert res["components"]["C1_detour_delay"]["label"] == "Unknown"
    assert res["data_gaps"]
    # Tier 2/3 not in burgas_south extract must be reported 'unknown', never 0
    tiers = res["components"]["C2_access_loss"]["tiers"]
    if tiers["essential"]["facility_count"] == 0:
        assert tiers["essential"]["status"] == "unknown"
        assert tiers["essential"]["people_losing_access"] is None


def test_acceptance_5_fire_adapter_overlap_and_no_overlap():
    net = network.load()

    # 1) Real CEMS EMSR738 replay (Yambol Region) against burgas_south.json -> honest no_overlap
    emsr_payload = json.loads((ROOT / "data" / "replay" / "emsr738_fire.json").read_text(encoding="utf-8"))
    fp_emsr = fire.from_replay(net, emsr_payload)
    assert fp_emsr.hazard == "fire"
    assert fp_emsr.event_id == "EMSR738"
    assert fp_emsr.closed_edges == []
    assert any("no_overlap" in n for n in fp_emsr.notes)

    # 2) Fire polygon overlapping a settlement, hospital, and road edge inside burgas_south.json
    # Build polygon directly around Tsarevo hospital/road (42.16..42.18, 27.84..27.86)
    tsarevo_poly = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "properties": {"name": "Test fire polygon"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[27.835, 42.150], [27.865, 42.150], [27.865, 42.175], [27.835, 42.175], [27.835, 42.150]]],
            },
        }],
    }
    fp_hit = fire.from_geojson(
        net, tsarevo_poly, event_id="FIRE-TSAREVO-TEST",
        observed_at=datetime(2024, 7, 18, 12, tzinfo=timezone.utc),
        duration_hours=24.0, buffer_m=500.0,
    )
    assert len(fp_hit.closed_edges) >= 1
    assert fp_hit.to_dict()["has_overlap"] is True
    res = costs.evaluate(net, fp_hit, traffic_mode="road_class_default", seasonal_multiplier=2.0)
    assert res["closed_edge_count"] == len(fp_hit.closed_edges)
    assert res["components"]["C5_displacement"]["places_affected"] >= 1
    assert res["components"]["C4_service_outage"]["facilities_closed"] >= 1
    assert res["components"]["C1_detour_delay"]["traffic_source"] == "road_class_default"


def test_assumptions_report_and_c6_optional():
    report = assumptions.assumptions_report({"seasonal_multiplier": 2.5})
    names = {r["name"] for r in report}
    assert "service_tier.life_critical.threshold_min" in names
    assert "hazard.fire.buffer_m" in names
    assert "uncertainty.monte_carlo_seed" in names

    net = network.load()
    fp = flood.from_closures(net, ["X027"], duration_hours=24.0)
    without_vot = costs.evaluate(net, fp, journeys=1000, occupancy=1.5)
    assert without_vot["components"]["C6_economic_activity"] is None

    with_vot = costs.evaluate(net, fp, journeys=1000, occupancy=1.5, value_of_time=12.0)
    assert with_vot["components"]["C6_economic_activity"]["eur_p50"] > 0
