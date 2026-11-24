"""Acceptance tests for fixed-demand OD gravity C1 model (Section 4.2, A1)."""
from __future__ import annotations

import itertools
import math
import os
import time
from dataclasses import replace

import pytest

from app import costs, network, od_demand
from app.hazard_adapters import flood


def test_od_cache_distinguishes_network_identity_and_exact_beta(monkeypatch):
    base = network.load()
    places = [dict(p) for p in base.data["places"]]
    changed = [dict(p) for p in places]
    changed[0]["population"] = (changed[0].get("population") or 0) + 1000000
    first = network.Network({**base.data, "places": places})
    second = network.Network({**base.data, "places": changed})
    monkeypatch.setattr(od_demand, "id", lambda _: 1, raising=False)
    model1 = od_demand.build_od(first, beta=0.0500001)
    model2 = od_demand.build_od(second, beta=0.0500001)
    assert model1 is not model2
    assert model1.pops != model2.pops
    model3 = od_demand.build_od(second, beta=0.0500002)
    assert model3 is not model2 and model3.beta == 0.0500002
    assert od_demand.build_od(second, beta=0.0500002) is model3


def test_od_coverage_discloses_unknown_population_and_node_cap():
    base = network.load()
    places = [dict(p) for p in base.data["places"]]
    places[0]["population"] = None
    net = network.Network({**base.data, "places": places})
    model = od_demand.build_od(net, max_places=1)
    assert places[0]["name"] in model.unknown_population_places
    assert model.excluded_population_nodes > 0
    result = costs.evaluate(net, flood.from_closures(net, ["X027"]), journeys=1000, draws=0)
    assert any("OD population weighting excludes unknown population" in gap for gap in result["data_gaps"])


def test_od_coverage_names_omitted_settlements_the_closure_cuts_off_or_delays():
    from app import review

    net = network.load_region("emsr738")
    res = costs.evaluate(net, flood.from_closures(net, ["X042"]), journeys=1000, draws=0)
    cov = res["components"]["C1_detour_delay"]["od"]["coverage"]
    assert cov["modelled_places"] == cov["node_limit"] == 50
    assert cov["populated_places"] > 50 and 0 < cov["population_share"] < 1
    assert cov["place_pairs_with_baseline_path"] == cov["place_pairs"] == 50 * 49
    rows = cov["excluded_places_affected"]
    assert {r["name"] for r in rows} == {"Asparuhovo", "Sarnevo"}
    assert all(r["status"] == "isolated" and r["after_min"] is None and r["delta_min"] is None for r in rows)
    assert cov["excluded_population_affected"] == sum(r["population"] for r in rows) > 0
    assert {"Asparuhovo", "Sarnevo"} <= set(res["components"]["C3_isolation"]["disconnected_settlements"])
    assert any("outside the OD model's 50-place limit" in g for g in res["data_gaps"])
    assert any("извън лимита на OD модела" in g for g in res["data_gaps_bg"])
    item = next(i for i in review.review_checklist("scenario", res)["items"] if i["id"] == "od_coverage")
    assert "Asparuhovo, Sarnevo" in item["check_en"] and "Their trips are not in C1" in item["check_en"]
    assert "Пътуванията им не са в C1" in item["check_bg"]
    assert item["evidence"] == "$.components.C1_detour_delay.od.coverage"

    delayed = costs.evaluate(net, flood.from_closures(net, ["X027"]), journeys=1000, draws=0)
    rows = delayed["components"]["C1_detour_delay"]["od"]["coverage"]["excluded_places_affected"]
    assert rows and all(r["status"] == "detour" and r["delta_min"] > 0 for r in rows)
    assert rows == sorted(rows, key=lambda r: (-r["population"], r["name"]))


def test_od_coverage_is_complete_on_the_bundled_network():
    net = network.load()
    res = costs.evaluate(net, flood.from_closures(net, ["X027"]), journeys=1000, draws=0)
    cov = res["components"]["C1_detour_delay"]["od"]["coverage"]
    assert cov["population_share"] == 1.0 and cov["populated_places"] == cov["modelled_places"]
    assert cov["excluded_places_affected"] == [] and cov["excluded_population_affected"] == 0
    assert not any("outside the OD model" in g for g in res["data_gaps"])


def test_od_1_x024_alone_zero_affected_pairs():
    net = network.load()
    fp = flood.from_closures(net, ["X024"], event_id="X024", duration_hours=24.0)
    res = costs.evaluate(net, fp, hours=24.0, journeys=2500, occupancy=1.5, draws=0)
    c1 = res["components"]["C1_detour_delay"]
    assert c1["c1_method"] == "od_gravity"
    assert c1["od"]["c1_person_hours"] == 0
    assert c1["od"]["affected_pairs"] == 0
    assert c1["proxy_person_hours"] == 1894
    assert c1["proxy_method"] == "worst_detour_proxy (sensitivity)"


def test_od_2_x027_alone_rerouted_below_proxy():
    net = network.load()
    fp = flood.from_closures(net, ["X027"], event_id="X027", duration_hours=24.0)
    res = costs.evaluate(net, fp, hours=24.0, journeys=2500, occupancy=1.5, draws=0)
    c1 = res["components"]["C1_detour_delay"]
    od = c1["od"]
    assert od["unserved_trips_per_day"] == 0.0
    assert 0 < od["c1_person_hours"] < c1["proxy_person_hours"]
    assert od["mean_detour_min"] < c1["max_detour_min"]
    # Fixed no-closure baseline scaling across all OD pairs on base graph (296 p-h for journeys=2500)
    assert abs(od["c1_person_hours"] - 296) <= 5
    # Per-crossing assignment preserves full crossing throughput (3,002 p-h)
    res_ct = costs.evaluate(net, fp, hours=24.0, crossing_traffic={"X027": 2500}, occupancy=1.5, draws=0)
    assert 0 < res_ct["components"]["C1_detour_delay"]["person_hours"] < c1["proxy_person_hours"]


def test_od_3_x045_alone_all_affected_unserved():
    net = network.load()
    fp = flood.from_closures(net, ["X045"], event_id="X045", duration_hours=24.0)
    res = costs.evaluate(net, fp, hours=24.0, journeys=2500, occupancy=1.5, draws=0)
    od = res["components"]["C1_detour_delay"]["od"]
    assert od["c1_person_hours"] == 0
    assert 0 < od["unserved_trips_per_day"] < 2500.0
    assert abs(od["rerouted_trips_per_day"] + od["unserved_trips_per_day"] + od["unaffected_trips_per_day"] - 2500.0) < 1e-6

    res_ct = costs.evaluate(net, fp, hours=24.0, crossing_traffic={"X045": 2500}, occupancy=1.5, draws=0)
    assert res_ct["components"]["C1_detour_delay"]["person_hours"] == 0
    assert abs(res_ct["components"]["C1_detour_delay"]["blocked_journeys_per_day"] - 2500.0) < 1e-6


def test_od_4_mixed_x027_x045_partial_unserved():
    net = network.load()
    fp = flood.from_closures(net, ["X027", "X045"], event_id="S1", duration_hours=24.0)
    res = costs.evaluate(net, fp, hours=24.0, journeys=2500, occupancy=1.5, draws=0)
    c1 = res["components"]["C1_detour_delay"]
    od = c1["od"]
    assert 0 < od["unserved_trips_per_day"] < 2500.0
    assert c1["unserved_demand"] == "partial"
    assert abs(c1["blocked_journeys_per_day"] - od["unserved_trips_per_day"]) < 1e-6
    assert abs(od["c1_person_hours"] - 258) <= 5
    res_x045 = costs.evaluate(net, flood.from_closures(net, ["X045"], duration_hours=24.0), hours=24.0, journeys=2500, occupancy=1.5, draws=0)
    assert od["unserved_trips_per_day"] >= res_x045["components"]["C1_detour_delay"]["od"]["unserved_trips_per_day"]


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

    w_base = 0.0
    w_uns = 0.0
    rer_terms = []
    for i in nodes:
        t0_map = nx.single_source_dijkstra_path_length(g_base, i, weight="min")
        t1_map = nx.single_source_dijkstra_path_length(g_scen, i, weight="min")
        for j in nodes:
            if i == j or j not in t0_map:
                continue
            t0 = t0_map[j]
            w = by_node[i] * by_node[j] * math.exp(-beta * t0)
            w_base += w
            if j not in t1_map:
                w_uns += w
            elif t1_map[j] > t0 + 1e-6:
                rer_terms.append((w, t1_map[j] - t0))

    scale = journeys / w_base
    nx_c1 = sum(scale * w * occ * (dt / 60.0) for w, dt in rer_terms) * (hours / 24.0)
    nx_uns = scale * w_uns

    od = od_demand.build_od(net, beta=beta)
    got = od_demand.evaluate_od(od, net, closed, journeys=journeys, occupancy=occ, hours=hours)
    assert abs(got["c1_person_hours"] - nx_c1) / max(1.0, nx_c1) < 0.005
    assert abs(got["unserved_trips_per_day"] - nx_uns) / max(0.1, nx_uns) < 0.005


def test_od_6_monotonicity_and_beta_sanity():
    net = network.load()
    od = od_demand.build_od(net, beta=0.05)
    r1 = od_demand.evaluate_od(od, net, net.closed_edges(["X027"]), journeys=2500, occupancy=1.5, hours=24)
    r2 = od_demand.evaluate_od(od, net, net.closed_edges(["X027", "X045"]), journeys=2500, occupancy=1.5, hours=24)
    tot1 = r1["c1_person_hours"] + r1["unserved_person_hours_equiv"]
    tot2 = r2["c1_person_hours"] + r2["unserved_person_hours_equiv"]
    assert tot2 >= tot1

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


def test_a1_conservation_and_monotonicity_all_subsets_burgas():
    base = network.load()
    subsets = [(), ("X027",), ("X045",), ("X027", "X045")]

    for region_name, expected_iso in (("burgas_south_rezovo", 2485), ("burgas_south", 2415)):
        net = base if region_name == "burgas_south" else network.load_region(region_name)
        mapped_ct = {
            cid: vol
            for raw_cid, vol in (("X027", 2500.0), ("X045", 1000.0))
            for cid in network.region_crossings(base, region_name, net, [raw_cid])
        }
        mode_configs = (
            ("journeys", {"journeys": 2500.0, "crossing_traffic": None}),
            ("crossing_traffic", {"journeys": None, "crossing_traffic": mapped_ct}),
        )

        for mode_label, traffic_kwargs in mode_configs:
            results: dict[tuple[str, ...], dict] = {}
            for subset in subsets:
                mapped = network.region_crossings(base, region_name, net, list(subset)) if subset else []
                fp = flood.from_closures(net, mapped, event_id="+".join(subset) or "none", duration_hours=24.0)
                res = costs.evaluate(
                    net, fp, hours=24.0, occupancy=1.5, draws=0, **traffic_kwargs,
                )
                c1 = res["components"]["C1_detour_delay"]
                od = c1["od"]
                assert od["traffic_input_source"] == mode_label
                assert c1["traffic_input_source"] == mode_label
                total = od["rerouted_trips_per_day"] + od["unserved_trips_per_day"] + od["unaffected_trips_per_day"]
                assert abs(total - od["baseline_trips_per_day"]) < 1e-6
                if mode_label == "journeys":
                    assert abs(od["baseline_trips_per_day"] - 2500.0) < 1e-6
                if not subset:
                    assert c1["person_hours"] == 0
                    assert od["rerouted_trips_per_day"] == 0.0
                    assert od["unserved_trips_per_day"] == 0.0
                    assert abs(od["unaffected_trips_per_day"] - od["baseline_trips_per_day"]) < 1e-6
                if "X045" in subset:
                    assert res["components"]["C3_isolation"]["people_isolated"] == expected_iso
                results[subset] = od

            for s, t in itertools.product(subsets, subsets):
                if set(s).issubset(set(t)):
                    s_aff = results[s]["rerouted_trips_per_day"] + results[s]["unserved_trips_per_day"]
                    t_aff = results[t]["rerouted_trips_per_day"] + results[t]["unserved_trips_per_day"]
                    assert results[s]["unserved_trips_per_day"] <= results[t]["unserved_trips_per_day"] + 1e-9
                    assert s_aff <= t_aff + 1e-9


def test_a1_monotonicity_and_conservation_s2_subset():
    net_emsr = network.load_region("emsr738")
    subsets = [(), ("X059",), ("X059", "X060", "X061")]
    # X059 and X060 have no baseline OD paths in this extract; only zero counts
    # are compatible with testing the represented flows through X061.
    ct = {"X059": 0.0, "X060": 0.0, "X061": 500.0}

    for mode_kwargs in ({"journeys": 1500.0}, {"crossing_traffic": ct}):
        results = {}
        for subset in subsets:
            fp = flood.from_closures(net_emsr, list(subset), event_id="+".join(subset) or "none", duration_hours=72.0)
            res = costs.evaluate(net_emsr, fp, hours=72.0, occupancy=1.5, draws=0, **mode_kwargs)
            od = res["components"]["C1_detour_delay"]["od"]
            tot = od["rerouted_trips_per_day"] + od["unserved_trips_per_day"] + od["unaffected_trips_per_day"]
            assert abs(tot - od["baseline_trips_per_day"]) < 1e-6
            if not subset:
                assert res["components"]["C1_detour_delay"]["person_hours"] == 0
                assert od["unserved_trips_per_day"] == 0.0
            results[subset] = od
        for s, t in itertools.product(subsets, subsets):
            if set(s).issubset(set(t)):
                s_aff = results[s]["rerouted_trips_per_day"] + results[s]["unserved_trips_per_day"]
                t_aff = results[t]["rerouted_trips_per_day"] + results[t]["unserved_trips_per_day"]
                assert results[s]["unserved_trips_per_day"] <= results[t]["unserved_trips_per_day"] + 1e-9
                assert s_aff <= t_aff + 1e-9


def test_a1_overlap_counted_once_and_residuals_reported():
    base = network.load()
    net = network.load_region("burgas_south_rezovo")
    od = od_demand.build_od(net)
    mapped_pair = network.region_crossings(base, "burgas_south_rezovo", net, ["X027", "X045"])
    c_a, c_b = mapped_pair[0], mapped_pair[1]
    ct = {c_a: 2500.0, c_b: 1000.0}

    r_a = od_demand.evaluate_od(od, net, net.closed_edges([c_a]), crossing_traffic=ct, occupancy=1.5, hours=24.0)
    r_b = od_demand.evaluate_od(od, net, net.closed_edges([c_b]), crossing_traffic=ct, occupancy=1.5, hours=24.0)
    r_ab = od_demand.evaluate_od(od, net, net.closed_edges([c_a, c_b]), crossing_traffic=ct, occupancy=1.5, hours=24.0)

    aff_a = r_a["rerouted_trips_per_day"] + r_a["unserved_trips_per_day"]
    aff_b = r_b["rerouted_trips_per_day"] + r_b["unserved_trips_per_day"]
    aff_ab = r_ab["rerouted_trips_per_day"] + r_ab["unserved_trips_per_day"]
    assert aff_ab < aff_a + aff_b

    resids = r_ab["crossing_traffic_residuals"]
    assert resids is not None and c_a in resids and c_b in resids
    assert abs((resids[c_a]["entered"] + resids[c_b]["entered"]) - (resids[c_a]["assigned"] + resids[c_b]["assigned"])) < 0.5
    assert resids[c_a]["residual"] == 185.0 and resids[c_a]["mismatch"]
    assert resids[c_b]["residual"] == -185.0 and resids[c_b]["mismatch"]

    r_single = od_demand.evaluate_od(od, net, net.closed_edges([c_a]), crossing_traffic={c_a: 2500.0}, occupancy=1.5, hours=24.0)
    assert r_single["crossing_traffic_residuals"][c_a]["residual"] == 0.0
    assert not r_single["crossing_traffic_residuals"][c_a]["mismatch"]

    r_zero = od_demand.evaluate_od(od, net, net.closed_edges([c_a]), crossing_traffic={c_a: 0.0, c_b: 1000.0}, occupancy=1.5, hours=24.0)
    assert r_zero["crossing_traffic_residuals"][c_a]["entered"] == 0.0
    assert r_zero["crossing_traffic_residuals"][c_a]["assigned"] > 0
    assert r_zero["crossing_traffic_residuals"][c_a]["mismatch"]


def test_a1_no_baseline_path_reported_even_for_zero_count():
    net = network.load()
    od = od_demand.build_od(net)
    for model in (od, replace(od, all_pairs=())):
        result = od_demand.evaluate_od(model, net, frozenset(), crossing_traffic={"X024": 0.0}, occupancy=1.5, hours=24.0)
        row = result["crossing_traffic_residuals"]["X024"]
        assert row["entered"] == row["assigned"] == row["residual"] == 0.0
        assert not row["mismatch"]
        assert "no place-to-place baseline OD path" in row["note"]

    cost = costs.evaluate(net, flood.from_closures(net, ["X024"], duration_hours=24.0), hours=24.0, crossing_traffic={"X024": 0.0}, draws=0)
    assert any("No baseline place-to-place OD path uses crossing(s): X024" in gap for gap in cost["data_gaps"])


def test_missing_baseline_od_paths_do_not_turn_positive_traffic_into_zero(monkeypatch):
    net = network.load()
    od = replace(od_demand.build_od(net), all_pairs=())
    closed = net.closed_edges(["X027"])
    result = od_demand.evaluate_od(od, net, closed, journeys=2500, occupancy=1.5, hours=24)
    assert result["no_baseline_paths"]
    assert result["c1_person_hours"] is None
    assert result["unserved_trips_per_day"] is None
    assert result["baseline_trips_per_day"] is None
    zero = od_demand.evaluate_od(od, net, closed, journeys=0, occupancy=1.5, hours=24)
    assert zero["c1_person_hours"] == 0 and zero["unserved_trips_per_day"] == 0
    open_result = od_demand.evaluate_od(od, net, frozenset(), journeys=2500, occupancy=1.5, hours=24)
    assert open_result["c1_person_hours"] == 0 and open_result["baseline_trips_per_day"] is None
    monkeypatch.setattr(od_demand, "build_od", lambda *args, **kwargs: od)
    cost = costs.evaluate(net, flood.from_closures(net, ["X027"]), journeys=2500, value_of_time=12.5, draws=10)
    c1 = cost["components"]["C1_detour_delay"]
    assert c1["status"] == "unknown" and c1["person_hours"] is None and c1["p50"] is None
    assert c1["blocked_journeys_per_day"] is None and c1["unserved_demand"] == "unknown"
    assert cost["components"]["C6_economic_activity"] is None
    assert any("No connected place-to-place baseline OD paths" in gap for gap in cost["data_gaps"])


def test_a1_positive_traffic_without_baseline_path_is_unknown_not_free():
    net = network.load()
    od = od_demand.build_od(net)
    closed = net.closed_edges(["X024"])
    for model in (od, replace(od, all_pairs=())):
        result = od_demand.evaluate_od(model, net, closed, crossing_traffic={"X024": 2500.0}, occupancy=1.5, hours=24.0)
        assert result["c1_person_hours"] is None
        assert result["unserved_trips_per_day"] is None
        assert all(value is None for value in result["beta_band"].values())

    cost = costs.evaluate(
        net, flood.from_closures(net, ["X024"], duration_hours=24.0),
        hours=24.0, crossing_traffic={"X024": 2500.0}, value_of_time=12.5, draws=10,
    )
    c1 = cost["components"]["C1_detour_delay"]
    assert c1["status"] == "unknown"
    assert c1["person_hours"] is None and c1["p50"] is None
    assert c1["blocked_journeys_per_day"] is None and c1["unserved_demand"] == "unknown"
    assert cost["components"]["C6_economic_activity"] is None


def test_a1_partial_traffic_is_labelled_and_not_monetized():
    net = network.load()
    cost = costs.evaluate(
        net, flood.from_closures(net, ["X027", "X045"], duration_hours=24.0),
        hours=24.0, crossing_traffic={"X027": 2500.0}, value_of_time=12.5, draws=10,
    )
    c1 = cost["components"]["C1_detour_delay"]
    assert c1["person_hours"] is not None
    assert c1["status"] == "partial_traffic"
    assert c1["label"] == "Partial (modelled)"
    assert c1["od"]["unknown_traffic_affected_pairs"] > 0
    assert any("unanchored" in gap and "affected OD pair" in gap for gap in cost["data_gaps"])
    assert cost["components"]["C6_economic_activity"] is None


def test_a1_unanchored_affected_pairs_without_crossing_name_are_not_monetized():
    net = network.load()
    od = od_demand.build_od(net)
    edge = 908
    assert edge not in od.edge_to_crossings
    cost = costs.evaluate(
        net, closed_edges=frozenset({edge}), hours=24.0,
        crossing_traffic={"X027": 2500.0}, value_of_time=12.5, draws=10,
    )
    c1 = cost["components"]["C1_detour_delay"]
    assert c1["od"]["unknown_traffic_crossings"] == []
    assert c1["od"]["unknown_traffic_affected_pairs"] > 0
    assert c1["status"] == "partial_traffic"
    assert cost["components"]["C6_economic_activity"] is None


def test_a1_input_precedence_unknown_traffic_and_proxy_label():
    net = network.load()
    fp_both = flood.from_closures(net, ["X027", "X045"], duration_hours=24.0)

    # crossing_traffic takes precedence over scalar journeys and states which input was used
    res_prec = costs.evaluate(
        net, fp_both, hours=24.0, journeys=9999.0, crossing_traffic={"X027": 2500.0, "X045": 1000.0},
        occupancy=1.5, value_of_time=12.5, draws=10,
    )
    c1_prec = res_prec["components"]["C1_detour_delay"]
    assert c1_prec["traffic_input_source"] == "crossing_traffic"
    assert res_prec["assumptions"]["traffic_input_source"] == "crossing_traffic"
    assert res_prec["headline"]["detour_delay"]["traffic_input_source"] == "crossing_traffic"
    assert c1_prec["proxy_method"] == "worst_detour_proxy (sensitivity)"
    assert c1_prec["method_range_person_hours"]["proxy_method"] == "worst_detour_proxy (sensitivity)"

    # Neither input given under user mode -> unknown, no default, no EUR
    res_unk = costs.evaluate(net, fp_both, hours=24.0, traffic_mode="user", value_of_time=12.5, draws=0)
    assert res_unk["components"]["C1_detour_delay"]["person_hours"] is None
    assert res_unk["components"]["C1_detour_delay"]["traffic_input_source"] == "unknown"
    assert res_unk["components"]["C6_economic_activity"] is None

    # Closed crossing missing from crossing_traffic -> flagged as unknown, no EUR
    res_partial_unk = costs.evaluate(
        net, flood.from_closures(net, ["X045"], duration_hours=24.0),
        hours=24.0, crossing_traffic={"X027": 2500.0}, occupancy=1.5, value_of_time=12.5, draws=10,
    )
    assert res_partial_unk["components"]["C1_detour_delay"]["person_hours"] is None
    assert res_partial_unk["components"]["C1_detour_delay"]["status"] == "unknown"
    assert "X045" in res_partial_unk["components"]["C1_detour_delay"]["od"]["unknown_traffic_crossings"]
    assert res_partial_unk["components"]["C6_economic_activity"] is None
    assert any("Unknown traffic volume for closed crossing(s): X045" in g for g in res_partial_unk["data_gaps"])


def test_a1_api_backward_compatible_journeys_and_crossing_traffic(client):
    r_legacy = client.post("/v1/costs/scenario", json={
        "region": "burgas_south_rezovo",
        "crossings": ["X027", "X045"],
        "hours": 24,
        "journeys": 2500,
        "occupancy": 1.5,
    })
    assert r_legacy.status_code == 200, r_legacy.text
    legacy = r_legacy.json()
    assert legacy["components"]["C3_isolation"]["people_isolated"] == 2485
    assert legacy["components"]["C1_detour_delay"]["traffic_input_source"] == "journeys"
    od_leg = legacy["components"]["C1_detour_delay"]["od"]
    assert abs(od_leg["rerouted_trips_per_day"] + od_leg["unserved_trips_per_day"] + od_leg["unaffected_trips_per_day"] - 2500.0) < 1e-6

    r_ct = client.post("/v1/costs/scenario", json={
        "region": "burgas_south_rezovo",
        "crossings": ["X027", "X045"],
        "hours": 24,
        "journeys": 9999,
        "crossing_traffic": {"X027": 2500, "X045": 1000},
        "occupancy": 1.5,
    })
    assert r_ct.status_code == 200, r_ct.text
    ct_body = r_ct.json()
    assert ct_body["components"]["C3_isolation"]["people_isolated"] == 2485
    assert ct_body["components"]["C1_detour_delay"]["traffic_input_source"] == "crossing_traffic"
    assert ct_body["components"]["C1_detour_delay"]["proxy_method"] == "worst_detour_proxy (sensitivity)"
    od_ct = ct_body["components"]["C1_detour_delay"]["od"]
    assert abs(od_ct["rerouted_trips_per_day"] + od_ct["unserved_trips_per_day"] + od_ct["unaffected_trips_per_day"] - od_ct["baseline_trips_per_day"]) < 1e-6
    assert sum(row["residual"] for row in od_ct["crossing_traffic_residuals"].values()) == 0
    assert all(row["mismatch"] for row in od_ct["crossing_traffic_residuals"].values())
    assert any("OD-assigned traffic does not match supplied counts" in gap for gap in ct_body["data_gaps"])

    r_zero = client.post("/v1/costs/scenario", json={
        "region": "burgas_south_rezovo",
        "crossings": [],
        "hours": 24,
        "journeys": 2500,
        "occupancy": 1.5,
    })
    assert r_zero.status_code == 200, r_zero.text
    zero_body = r_zero.json()
    assert zero_body["components"]["C1_detour_delay"]["person_hours"] == 0
    assert zero_body["components"]["C1_detour_delay"]["blocked_journeys_per_day"] == 0.0

    r_bad = client.post("/v1/costs/scenario", json={
        "region": "burgas_south_rezovo",
        "crossings": ["X027"],
        "crossing_traffic": {"X027": -10},
    })
    assert r_bad.status_code == 422


def test_road_class_default_anchors_flow_at_each_closed_crossing():
    net = network.load()
    fp = flood.from_closures(net, ["X027"], event_id="X027", duration_hours=24.0)
    res = costs.evaluate(net, fp, hours=24.0, traffic_mode="road_class_default", draws=0)
    c1 = res["components"]["C1_detour_delay"]
    assert c1["road_class_crossing_traffic"] == {"X027": 1200.0}
    assert c1["daily_journeys"] == 1200.0
    assert c1["status"] == "assumed_fallback" and c1["label"] == "Assumed"
    # The default is traffic on the closed road: all of it passes the closure, not a gravity share.
    assert abs(c1["od"]["rerouted_trips_per_day"] - 1200.0) < 1e-6
    same_as_count = costs.evaluate(net, fp, hours=24.0, crossing_traffic={"X027": 1200.0}, draws=0)
    assert c1["person_hours"] == same_as_count["components"]["C1_detour_delay"]["person_hours"]
    assert c1["person_hours"] > 1000
    assert res["run"]["run_id"] != same_as_count["run"]["run_id"]


def test_road_class_default_leaves_out_closed_crossings_no_modelled_trip_uses():
    from app.agent import tools

    net = network.load_region("emsr738")
    fp = tools.load_replay_fire(net, "EMSR738")
    res = costs.evaluate(net, fp, traffic_mode="road_class_default", value_of_time=12.5, draws=0)
    c1 = res["components"]["C1_detour_delay"]
    assert c1["road_class_crossing_traffic"] == {"X059": 600.0, "X060": 600.0, "X061": 600.0}
    assert c1["od"]["road_class_off_od_crossings"] == ["X059", "X060"]
    assert c1["status"] == "partial_traffic" and c1["label"] == "Assumed"
    assert abs(c1["blocked_journeys_per_day"] - 600.0) < 1e-6
    assert res["components"]["C6_economic_activity"] is None
    assert any(g.startswith("Road-class default traffic at closed crossing(s) X059, X060") for g in res["data_gaps"])
    assert not any(g.startswith("Unknown traffic volume") for g in res["data_gaps"])


def test_road_class_default_without_a_closed_crossing_is_spread_and_flagged():
    net = network.load()
    on_crossing = {ei for c in net.crossings.values() for ei in c.get("edges") or ()}
    edge = next(ei for ei, e in enumerate(net.edges) if ei not in on_crossing and e.get("road"))
    res = costs.evaluate(net, closed_edges=frozenset([edge]), hours=24.0, traffic_mode="road_class_default", draws=0)
    c1 = res["components"]["C1_detour_delay"]
    assert c1["road_class_crossing_traffic"] is None
    assert c1["daily_journeys"] == costs._default_traffic_for_edges(net, frozenset([edge]))
    assert any(g.startswith("No closed crossing can anchor the road-class default traffic") for g in res["data_gaps"])