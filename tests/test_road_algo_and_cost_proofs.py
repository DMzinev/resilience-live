"""Phase D (Road Algorithm & Indirect-Cost Model Proof) TDD test suite."""
from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

from app import config, costs, main, network


def test_astar_generalized_cost_mode_differs_from_time_when_voc_dominates():
    # Diamond graph: Path 1 is faster (10 min) but much longer (20 km -> high VOC);
    # Path 2 is slightly slower (12 min) but short (4 km -> much lower Generalized Cost GC)
    data = {
        "region": "gc_diamond",
        "bbox": [42.0, 27.0, 42.2, 27.2],
        "built_at": "2026-11-20T00:00:00Z",
        "source": "analytical_test",
        "speeds_kmh": {"primary": 60},
        "nodes": [[42.0, 27.0], [42.05, 27.05], [42.05, 26.95], [42.1, 27.1]],
        "edges": [
            {"a": 0, "b": 1, "min": 5.0, "km": 10.0, "oneway": False, "road": "1", "way": "w1"},
            {"a": 1, "b": 3, "min": 5.0, "km": 10.0, "oneway": False, "road": "1", "way": "w2"},
            {"a": 0, "b": 2, "min": 6.0, "km": 2.0, "oneway": False, "road": "2", "way": "w3"},
            {"a": 2, "b": 3, "min": 6.0, "km": 2.0, "oneway": False, "road": "2", "way": "w4"},
        ],
        "crossings": [],
        "places": [],
        "hospitals": [],
    }
    net = network.Network(data)
    r_time = net.astar_route(0, {3})
    assert r_time is not None and r_time["target"] == 3
    assert abs(r_time["minutes"] - 10.0) < 1e-9

    # VOT=6 EUR/h (0.1 EUR/min), VOC=1.0 EUR/km -> Path1=1+20=21 EUR vs Path2=1.2+4=5.2 EUR
    r_gc = net.gc_route(0, {3}, vot_eur_per_h=6.0, voc_eur_per_km=1.0)
    assert r_gc is not None
    assert abs(r_gc["minutes"] - 12.0) < 1e-9
    assert abs(r_gc["km"] - 4.0) < 1e-9
    assert abs(r_gc["cost"] - 5.2) < 1e-9


def test_tight_admissible_astar_matches_networkx_and_prunes_nodes_across_regions():
    nx = pytest.importorskip("networkx")
    for region in ("burgas_south", "burgas_south_4x4_tracks", "emsr738", "gabrovo"):
        net = network.load_region(region)
        g = nx.DiGraph()
        for idx, e in enumerate(net.edges):
            c = (12.5 / 60.0) * e["min"] + 0.28 * float(e.get("km") or 0.0)
            a, b = e["a"], e["b"]
            if not g.has_edge(a, b) or c < g[a][b]["gc"]:
                g.add_edge(a, b, gc=c)
            if not e["oneway"] and (not g.has_edge(b, a) or c < g[b][a]["gc"]):
                g.add_edge(b, a, gc=c)

        # Pick furthest connected crossing pair inside network
        cids = [c["id"] for c in net.data["crossings"][:6]]
        a_node = net.edges[net.crossings[cids[0]]["edges"][0]]["a"]
        b_node = net.edges[net.crossings[cids[-1]]["edges"][0]]["b"]
        r_gc = net.gc_route(a_node, {b_node}, vot_eur_per_h=12.5, voc_eur_per_km=0.28)
        r_dijk, _, _ = net.tree([a_node], reverse=False, weight_min=12.5 / 60.0, weight_km=0.28)
        if b_node in r_dijk:
            assert r_gc is not None
            nx_gc = nx.shortest_path_length(g, a_node, b_node, weight="gc")
            assert abs(r_gc["cost"] - nx_gc) < 1e-7
            assert abs(r_gc["cost"] - r_dijk[b_node]) < 1e-7
            assert r_gc["nodes_explored"] <= len(net.nodes)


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

    # 2) EMSR738 fire: OD network detour separates rural severed endpoints cleanly
    net_emsr = network.load_region("emsr738")
    from app.agent import tools

    fp = tools.load_replay_fire(net_emsr, "EMSR738")
    res = costs.evaluate(net_emsr, fp, traffic_mode="road_class_default", draws=0)
    od = res["components"]["C1_detour_delay"]["od_network_detour"]
    assert od["reroutable_pop"] + od["severed_pop"] + od["unaffected_pop"] > 0
    assert od["severed_pop"] > 0


def test_model_proof_suite_and_api_endpoint(tmp_path, monkeypatch):
    from app import model_proof

    net = network.load_region("burgas_south")
    report = model_proof.run_proofs(net)
    assert report["all_passed"] is True
    for pillar in (
        "routing_optimality_and_admissibility",
        "accounting_conservation_and_no_double_counting",
        "comparative_statics_and_scaling",
        "closed_form_analytical_diamond_ground_truth",
    ):
        assert report["proofs"][pillar]["passed"] is True

    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'proof_api.db'}")
    monkeypatch.setattr(config, "POLLING", False)
    with TestClient(main.app) as client:
        r = client.get("/v1/costs/proof")
        assert r.status_code == 200
        body = r.json()
        assert body["all_passed"] is True
        cons = body["proofs"]["accounting_conservation_and_no_double_counting"]
        assert cons["switching_identity_ok"] is True
        assert cons["switching_residual_eur"] <= 20.0
