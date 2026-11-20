"""Acceptance tests for population-weighted OD gravity C1 model (Section 4.2)."""
from __future__ import annotations

import math
import os
import time

import pytest

from app import costs, network, od_demand
from app.hazard_adapters import flood


def test_od_1_x024_alone_zero_affected_pairs():
    net = network.load()
    fp = flood.from_closures(net, ["X024"], event_id="X024", duration_hours=24.0)
    res = costs.evaluate(net, fp, hours=24.0, journeys=2500, occupancy=1.5, draws=0)
    c1 = res["components"]["C1_detour_delay"]
    assert c1["c1_method"] == "od_gravity"
    assert c1["od"]["c1_person_hours"] == 0
    assert c1["od"]["affected_pairs"] == 0
    assert c1["proxy_person_hours"] == 1894


def test_od_2_x027_alone_rerouted_below_proxy():
    net = network.load()
    fp = flood.from_closures(net, ["X027"], event_id="X027", duration_hours=24.0)
    res = costs.evaluate(net, fp, hours=24.0, journeys=2500, occupancy=1.5, draws=0)
    c1 = res["components"]["C1_detour_delay"]
    od = c1["od"]
    assert od["unserved_trips_per_day"] == 0.0
    assert 0 < od["c1_person_hours"] < c1["proxy_person_hours"]
    assert od["mean_detour_min"] < c1["max_detour_min"]
    assert abs(od["c1_person_hours"] - 2995) <= 60  # within 2% of 2,995


def test_od_3_x045_alone_all_affected_unserved():
    net = network.load()
    fp = flood.from_closures(net, ["X045"], event_id="X045", duration_hours=24.0)
    res = costs.evaluate(net, fp, hours=24.0, journeys=2500, occupancy=1.5, draws=0)
    od = res["components"]["C1_detour_delay"]["od"]
    assert od["c1_person_hours"] == 0
    assert abs(od["unserved_trips_per_day"] - 2500.0) <= 25.0


def test_od_4_mixed_x027_x045_partial_unserved():
    net = network.load()
    fp = flood.from_closures(net, ["X027", "X045"], event_id="S1", duration_hours=24.0)
    res = costs.evaluate(net, fp, hours=24.0, journeys=2500, occupancy=1.5, draws=0)
    c1 = res["components"]["C1_detour_delay"]
    od = c1["od"]
    assert 0 < od["unserved_trips_per_day"] < 2500.0
    assert c1["unserved_demand"] == "partial"
    assert abs(c1["blocked_journeys_per_day"] - od["unserved_trips_per_day"]) < 1e-6
    assert abs(od["c1_person_hours"] - 2478) <= 50
    assert abs(od["unserved_trips_per_day"] - 439) <= 10


def test_od_5_independent_networkx_recomputation():
    nx = pytest.importorskip("networkx")
    net = network.load()
    beta = 0.05
    journeys = 2500.0
    occ = 1.5
    hours = 24.0

    def _build_nx(closed_edges):
        g = nx.DiGraph()
        for idx in range(len(net.nodes)):
            g.add_node(idx)
        for ei, e in enumerate(net.edges):
            if ei in closed_edges:
                continue
            w = e["min"]
            a, b = e["a"], e["b"]
            if not g.has_edge(a, b) or w < g[a][b]["min"]:
                g.add_edge(a, b, min=w)
            if not e["oneway"] and (not g.has_edge(b, a) or w < g[b][a]["min"]):
                g.add_edge(b, a, min=w)
        return g

    g_base = _build_nx(frozenset())
    closed = net.closed_edges(["X027", "X045"])
    g_scen = _build_nx(closed)

    by_node: dict[int, float] = {}
    for p in net.data["places"]:
        pop = float(p.get("population") or 0.0)
        if pop > 0:
            by_node[p["node"]] = by_node.get(p["node"], 0.0) + pop
    nodes = [nd for nd, _ in sorted(by_node.items(), key=lambda kv: (-kv[1], kv[0]))[:50]]

    w_rer = w_uns = 0.0
    rer_terms = []
    for i in nodes:
        t0_map = nx.single_source_dijkstra_path_length(g_base, i, weight="min")
        t1_map = nx.single_source_dijkstra_path_length(g_scen, i, weight="min")
        for j in nodes:
            if i == j or j not in t0_map:
                continue
            t0 = t0_map[j]
            w = by_node[i] * by_node[j] * math.exp(-beta * t0)
            if j not in t1_map:
                w_uns += w
            elif t1_map[j] > t0 + 1e-6:
                w_rer += w
                rer_terms.append((w, t1_map[j] - t0))

    scale = journeys / (w_rer + w_uns)
    nx_c1 = sum(scale * w * occ * (dt / 60.0) for w, dt in rer_terms) * (hours / 24.0)
    nx_uns = scale * w_uns

    od = od_demand.build_od(net, beta=beta)
    got = od_demand.evaluate_od(od, net, closed, journeys=journeys, occupancy=occ, hours=hours)
    assert abs(got["c1_person_hours"] - nx_c1) / max(1.0, nx_c1) < 0.005
    assert abs(got["unserved_trips_per_day"] - nx_uns) / max(1.0, nx_uns) < 0.005


def test_od_6_monotonicity_and_beta_sanity():
    net = network.load()
    od = od_demand.build_od(net, beta=0.05)
    r1 = od_demand.evaluate_od(od, net, net.closed_edges(["X027"]), journeys=2500, occupancy=1.5, hours=24)
    r2 = od_demand.evaluate_od(od, net, net.closed_edges(["X027", "X045"]), journeys=2500, occupancy=1.5, hours=24)
    tot1 = r1["c1_person_hours"] + r1["unserved_person_hours_equiv"]
    tot2 = r2["c1_person_hours"] + r2["unserved_person_hours_equiv"]
    assert tot2 >= tot1

    # Higher beta concentrates weight on shorter-distance pairs crossing X027, increasing mean detour
    od_lo = od_demand.build_od(net, beta=0.02)
    od_hi = od_demand.build_od(net, beta=0.10)
    m_lo = od_demand.evaluate_od(od_lo, net, net.closed_edges(["X027"]), journeys=2500, occupancy=1.5, hours=24)["mean_detour_min"]
    m_hi = od_demand.evaluate_od(od_hi, net, net.closed_edges(["X027"]), journeys=2500, occupancy=1.5, hours=24)["mean_detour_min"]
    assert m_hi >= m_lo


def test_od_7_performance_under_300ms():
    if os.environ.get("CI_SLOW", "").strip() == "1":
        pytest.skip("CI_SLOW set")
    net = network.load()
    od = od_demand.build_od(net)
    closed = net.closed_edges(["X027", "X045"])
    t0 = time.perf_counter()
    od_demand.evaluate_od(od, net, closed, journeys=2500, occupancy=1.5, hours=24)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 300.0


def test_od_8_gabrovo_region_runs_cleanly():
    net_g = network.load_region("gabrovo")
    cid = net_g.data["crossings"][0]["id"]
    res = costs.evaluate(net_g, closed_edges=net_g.closed_edges([cid]), hours=24.0, journeys=1000, occupancy=1.5, draws=0)
    assert res["components"]["C1_detour_delay"]["c1_method"] in ("od_gravity", "worst_detour_proxy")
