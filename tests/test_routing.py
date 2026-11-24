"""Routing checks: A* against networkx and Dijkstra, corridor closures."""
from __future__ import annotations

import pytest

from app import costs, network


def test_astar_matches_networkx_across_regions():
    nx = pytest.importorskip("networkx")
    for region in ("burgas_south", "burgas_south_4x4_tracks", "emsr738", "gabrovo"):
        net = network.load_region(region)
        g = nx.DiGraph()
        for e in net.edges:
            a, b = e["a"], e["b"]
            if not g.has_edge(a, b) or e["min"] < g[a][b]["min"]:
                g.add_edge(a, b, min=e["min"])
            if not e["oneway"] and (not g.has_edge(b, a) or e["min"] < g[b][a]["min"]):
                g.add_edge(b, a, min=e["min"])

        cids = [c["id"] for c in net.data["crossings"][:6]]
        a_node = net.edges[net.crossings[cids[0]]["edges"][0]]["a"]
        b_node = net.edges[net.crossings[cids[-1]]["edges"][0]]["b"]
        route = net.astar_route(a_node, {b_node})
        dijkstra = net.times([a_node], reverse=False)
        if b_node in dijkstra:
            assert route is not None
            assert abs(route["minutes"] - nx.shortest_path_length(g, a_node, b_node, weight="min")) < 1e-7
            assert abs(route["minutes"] - dijkstra[b_node]) < 1e-7


def test_corridor_boundary_bypass_resolves_multi_edge_closure_and_od_emsr738():
    # 1) Multi-edge contiguous corridor closure on burgas_south (bridge + adjacent feeder edge on Road 99)
    net_bs = network.load_region("burgas_south_rezovo")
    x027_edges = set(net_bs.crossings["X027"]["edges"])
    e0 = next(iter(x027_edges))
    n_a = net_bs.edges[e0]["a"]
    adj_edges = {ei for _, ei in net_bs.forward[n_a] if ei not in x027_edges}
    corridor = frozenset(x027_edges | ({next(iter(adj_edges))} if adj_edges else set()))
    dm_corridor = net_bs.detour_metrics(corridor)
    assert dm_corridor["corridor_bypasses"] >= 1
    assert dm_corridor["reroutable_edges"] >= 1
    assert dm_corridor["max_detour_min"] is not None and dm_corridor["max_detour_min"] > 0

    # 2) EMSR738 fire: the OD gravity model reports trips cut off by the burnt area
    net_emsr = network.load_region("emsr738")
    from app.agent import tools

    fp = tools.load_replay_fire(net_emsr, "EMSR738")
    res = costs.evaluate(net_emsr, fp, traffic_mode="road_class_default", draws=0)
    od = res["components"]["C1_detour_delay"]["od"]
    assert od["unserved_trips_per_day"] > 0


def test_one_way_carriageway_closure_is_not_reported_severed():
    # X008 is a dual carriageway (two one-way edges); every OD trip through it reroutes.
    net = network.load()
    closed = frozenset(net.crossings["X008"]["edges"])
    assert all(net.edges[ei]["oneway"] for ei in closed)
    dm = net.detour_metrics(closed)
    assert dm["severed_edges"] == 0
    assert dm["reroutable_edges"] == len(closed)
    assert net.detour("X008", closed) == dm["max_detour_min"] > 0

    c1 = costs.evaluate(net, None, closed_edges=closed, hours=24.0, journeys=2500.0, draws=0)["components"]["C1_detour_delay"]
    assert c1["status"] == "modelled"
    assert c1["od"]["unserved_pairs"] == 0
    assert c1["blocked_journeys_per_day"] == 0
    assert c1["person_hours"] > 0
    assert "c1 = 0" not in c1["note"].lower()

    # A two-way bridge or disconnected two-way pocket stays severed.
    x045 = frozenset(net.crossings["X045"]["edges"])
    assert not any(net.edges[ei]["oneway"] for ei in x045)
    assert net.detour_metrics(x045)["severed_edges"] > 0
    assert net.detour_metrics(frozenset(net.closed_edges(["X024", "X055"])))["severed_edges"] == 2
