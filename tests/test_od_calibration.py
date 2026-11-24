"""Tests for IPF count calibration, LOO gravity beta calibration, and evidence_ledger."""
from __future__ import annotations

import math

import pytest

from app import assumptions, costs, network, od_demand
from app.hazard_adapters import flood


def _synthetic_chain_network(*, include_middle_place: bool = False) -> network.Network:
    nodes = [[42.0, 27.0], [42.0, 27.1], [42.0, 27.2]]
    edges = [
        {"a": 0, "b": 1, "min": 10.0, "km": 10.0, "oneway": False, "road": "1", "way": 101},
        {"a": 1, "b": 2, "min": 10.0, "km": 10.0, "oneway": False, "road": "1", "way": 102},
    ]
    places = [
        {"name": "Start", "node": 0, "population": 1000, "kind": "town", "lat": 42.0, "lon": 27.0},
        {"name": "End", "node": 2, "population": 1000, "kind": "town", "lat": 42.0, "lon": 27.2},
    ]
    if include_middle_place:
        places.append({"name": "Mid", "node": 1, "population": 1000, "kind": "village", "lat": 42.0, "lon": 27.1})
    return network.Network({
        "region": "synthetic_chain",
        "nodes": nodes,
        "edges": edges,
        "crossings": [
            {"id": "C1", "name": "Bridge 1", "road": "1", "edges": [0], "lat": 42.0, "lon": 27.05},
            {"id": "C2", "name": "Bridge 2", "road": "1", "edges": [1], "lat": 42.0, "lon": 27.15},
        ],
        "hospitals": [{"name": "Care", "node": 0, "lat": 42.0, "lon": 27.0}],
        "services": [{"name": "Care", "node": 0, "lat": 42.0, "lon": 27.0, "tier": "life_critical"}],
        "places": places,
    })


def _synthetic_star_network() -> network.Network:
    # Hub at 0 with 4 spokes (1..4) at distinct travel times so gravity beta is identifiable
    nodes = [[42.0, 27.0], [42.0, 27.05], [42.0, 27.10], [42.0, 27.18], [42.0, 27.30]]
    times = [5.0, 12.0, 22.0, 38.0]
    edges = [
        {"a": 0, "b": idx + 1, "min": t, "km": t, "oneway": False, "road": "2", "way": 200 + idx}
        for idx, t in enumerate(times)
    ]
    crossings = [
        {"id": f"S{idx + 1}", "name": f"Spoke {idx + 1}", "road": "2", "edges": [idx], "lat": 42.0, "lon": 27.02 * (idx + 1)}
        for idx in range(4)
    ]
    places = [
        {"name": "Hub", "node": 0, "population": 5000, "kind": "town", "lat": 42.0, "lon": 27.0},
        {"name": "P1", "node": 1, "population": 1200, "kind": "village", "lat": 42.0, "lon": 27.05},
        {"name": "P2", "node": 2, "population": 1400, "kind": "village", "lat": 42.0, "lon": 27.10},
        {"name": "P3", "node": 3, "population": 1600, "kind": "village", "lat": 42.0, "lon": 27.18},
        {"name": "P4", "node": 4, "population": 2000, "kind": "village", "lat": 42.0, "lon": 27.30},
    ]
    return network.Network({
        "region": "synthetic_star",
        "nodes": nodes,
        "edges": edges,
        "crossings": crossings,
        "hospitals": [{"name": "Hub Care", "node": 0, "lat": 42.0, "lon": 27.0}],
        "services": [{"name": "Hub Care", "node": 0, "lat": 42.0, "lon": 27.0, "tier": "life_critical"}],
        "places": places,
    })


def _planted_crossing_traffic(net: network.Network, crossing_ids: list[str], beta: float, scale: float = 1e-5) -> dict[str, float]:
    od = od_demand.build_od(net, beta=beta)
    totals = {cid: 0.0 for cid in crossing_ids}
    for origin, dst, t0, cs in od.all_pairs:
        w = scale * od.pops[origin] * od.pops[dst] * math.exp(-beta * t0)
        for cid in cs:
            if cid in totals:
                totals[cid] += w
    return {cid: round(val, 2) for cid, val in totals.items()}


def test_ipf_feasible_convergence_zero_and_no_path_handling():
    net_rez = network.load_region("burgas_south_rezovo")
    od_rez = od_demand.build_od(net_rez)
    ipf = od_demand.ipf_calibrate_flows(od_rez, {"X027": 2500.0, "X046": 1000.0})
    assert ipf["converged"] is True
    assert ipf["feasible"] is True
    assert ipf["max_abs_residual"] <= 1e-2
    assert len(ipf["flows"]) == len(od_rez.all_pairs)
    assert ipf["residuals"]["X027"]["assigned"] == 2500.0
    assert ipf["residuals"]["X046"]["assigned"] == 1000.0
    assert not any(row["mismatch"] for row in ipf["residuals"].values())
    assert sum(f for f in ipf["flows"] if f is not None) == pytest.approx(ipf["baseline_total"])
    # Overlapping OD pairs are conserved once rather than double-counted
    assert ipf["baseline_total"] < 3500.0

    # Zero count on a supported crossing alongside a positive crossing count
    ipf_zero = od_demand.ipf_calibrate_flows(od_rez, {"X027": 2500.0, "X046": 0.0})
    assert ipf_zero["converged"] is True
    assert ipf_zero["feasible"] is True
    assert ipf_zero["residuals"]["X027"]["assigned"] == 2500.0
    assert ipf_zero["residuals"]["X046"]["assigned"] == 0.0

    # Crossing with no baseline place-to-place OD path (X024 on burgas_south)
    net_bs = network.load()
    od_bs = od_demand.build_od(net_bs)
    ipf_np = od_demand.ipf_calibrate_flows(od_bs, {"X027": 2500.0, "X024": 400.0})
    assert ipf_np["feasible"] is True
    assert ipf_np["residuals"]["X024"]["assigned"] == 0.0
    assert "no place-to-place baseline OD path" in ipf_np["residuals"]["X024"]["note"]


def test_ipf_detects_infeasible_conflict_on_synthetic_graph():
    # Start <-> End pairs always traverse both C1 and C2, so C1 and C2 cannot differ
    net = _synthetic_chain_network(include_middle_place=False)
    od = od_demand.build_od(net)
    conflict = od_demand.ipf_calibrate_flows(od, {"C1": 100.0, "C2": 500.0})
    assert conflict["feasible"] is False
    assert conflict["converged"] is False
    assert conflict["max_abs_residual"] == pytest.approx(400.0, abs=1e-3)

    zero_conflict = od_demand.ipf_calibrate_flows(od, {"C1": 0.0, "C2": 500.0})
    assert zero_conflict["feasible"] is False
    assert zero_conflict["max_abs_residual"] == pytest.approx(500.0, abs=1e-3)


def test_loo_validation_and_beta_calibration_on_synthetic_and_burgas_south():
    star = _synthetic_star_network()
    ct_star = _planted_crossing_traffic(star, ["S1", "S2", "S3", "S4"], beta=0.08, scale=1e-4)
    cal_star = od_demand.calibrate_gravity_beta(star, ct_star)
    assert cal_star["region"] == "synthetic_star"
    assert cal_star["evaluated_crossings"] == 4
    assert cal_star["low_power_warning"] is False
    assert abs(cal_star["best_beta"] - 0.08) <= 0.005
    assert cal_star["best_beta_mape_pct"] < 1.0
    assert cal_star["improvement_pct_points"] > 10.0
    assert cal_star["ipf_feasible"] is True
    assert cal_star["ipf_converged"] is True
    assert len(cal_star["grid"]) == 17

    # Zero-volume crossings keep pct_error=None and fall back to MAE + default_beta tie-breaking
    od_star = od_demand.build_od(star)
    loo_zero = od_demand.leave_one_out_traffic_validation(od_star, {"S1": 0.0, "S2": 0.0, "S3": 0.0})
    assert loo_zero["evaluated_crossings"] == 3
    assert loo_zero["mape_pct"] is None
    assert all(r["pct_error"] is None for r in loo_zero["rows"])
    cal_zero = od_demand.calibrate_gravity_beta(star, {"S1": 0.0, "S2": 0.0, "S3": 0.0})
    assert cal_zero["best_beta_mape_pct"] is None
    assert cal_zero["best_beta"] == assumptions.OD_GRAVITY_BETA

    # Burgas South with 2 crossings -> honest low_power_warning
    net_bs = network.load()
    cal_low = od_demand.calibrate_gravity_beta(net_bs, {"X027": 2500.0, "X045": 1000.0})
    assert cal_low["evaluated_crossings"] == 2
    assert cal_low["low_power_warning"] is True
    assert "Low-power warning" in cal_low["caveat_en"]
    assert "Предупреждение за ниска мощност" in cal_low["caveat_bg"]
    assert "origin-destination surveys" in cal_low["caveat_en"]

    # Burgas South with 5 crossings planted at beta=0.08 recovers ~0.08
    cids_5 = ["X008", "X019", "X015", "X027", "X045"]
    ct_bs = _planted_crossing_traffic(net_bs, cids_5, beta=0.08, scale=1e-5)
    cal_bs = od_demand.calibrate_gravity_beta(net_bs, ct_bs)
    assert cal_bs["evaluated_crossings"] == 5
    assert cal_bs["low_power_warning"] is False
    assert abs(cal_bs["best_beta"] - 0.08) <= 0.005
    assert cal_bs["best_beta_mape_pct"] < 1.0
    assert cal_bs["improvement_pct_points"] > 10.0
    row_by_id = {r["crossing"]: r for r in cal_bs["loo_rows"]}
    assert row_by_id["X027"]["name"] == net_bs.crossings["X027"]["name"]

    # Invalid beta_grid raises ValueError
    for bad_grid in ([], [0.0], [1.5], [-0.05]):
        with pytest.raises(ValueError):
            od_demand.calibrate_gravity_beta(net_bs, {"X027": 2500.0, "X045": 1000.0}, beta_grid=bad_grid)


def test_calibrate_counts_toggle_and_existing_anchors_preserved():
    net_rez = network.load_region("burgas_south_rezovo")
    fp_both = flood.from_closures(net_rez, ["X027", "X046"], event_id="S1", duration_hours=24.0)
    ct = {"X027": 2500.0, "X046": 1000.0}

    uncal = costs.evaluate(net_rez, fp_both, hours=24.0, crossing_traffic=ct, occupancy=1.5, draws=0)
    cal = costs.evaluate(net_rez, fp_both, hours=24.0, crossing_traffic=ct, occupancy=1.5, draws=0, calibrate_counts=True)

    assert "ipf_calibration" not in uncal["components"]["C1_detour_delay"]["od"]
    assert any("OD-assigned traffic does not match" in g for g in uncal["data_gaps"])

    od_cal = cal["components"]["C1_detour_delay"]["od"]
    assert od_cal["ipf_calibration"]["converged"] is True
    assert od_cal["ipf_calibration"]["feasible"] is True
    assert od_cal["ipf_calibration"]["max_abs_residual"] <= 1e-2
    assert all(not r["mismatch"] for r in od_cal["crossing_traffic_residuals"].values())
    assert not any("OD-assigned traffic does not match" in g for g in cal["data_gaps"])
    assert cal["run"]["run_id"] != uncal["run"]["run_id"]
    assert cal["components"]["C3_isolation"]["people_isolated"] == 2485

    # Explicit default anchors remain exact
    r_x027 = costs.evaluate(net_rez, flood.from_closures(net_rez, ["X027"], duration_hours=24.0),
                            hours=24.0, journeys=2500.0, occupancy=1.5, draws=0)
    assert r_x027["components"]["C1_detour_delay"]["person_hours"] == 270
    assert r_x027["components"]["C1_detour_delay"]["blocked_journeys_per_day"] == 0.0
    assert r_x027["components"]["C3_isolation"]["people_isolated"] == 0

    r_x045 = costs.evaluate(net_rez, flood.from_closures(net_rez, ["X046"], duration_hours=24.0),
                            hours=24.0, journeys=2500.0, occupancy=1.5, draws=0)
    assert r_x045["components"]["C1_detour_delay"]["person_hours"] == 0
    assert abs(r_x045["components"]["C1_detour_delay"]["blocked_journeys_per_day"] - 42.44619147) < 1e-6
    assert r_x045["components"]["C3_isolation"]["people_isolated"] == 2485

    r_both = costs.evaluate(net_rez, fp_both, hours=24.0, journeys=2500.0, occupancy=1.5, draws=0)
    assert r_both["components"]["C1_detour_delay"]["person_hours"] == 235
    assert abs(r_both["components"]["C1_detour_delay"]["blocked_journeys_per_day"] - 42.44619147) < 1e-6
    assert r_both["components"]["C3_isolation"]["people_isolated"] == 2485


def test_api_calibrate_traffic_and_scenario_calibrate_counts(client):
    net_bs = network.load()
    ct_5 = _planted_crossing_traffic(net_bs, ["X008", "X019", "X015", "X027", "X045"], beta=0.08, scale=1e-5)
    resp = client.post("/v1/calibrate/traffic", json={"region": "burgas_south", "crossing_traffic": ct_5})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    expected_keys = {
        "region", "evaluated_crossings", "default_beta", "default_beta_mape_pct", "best_beta",
        "best_beta_mape_pct", "improvement_pct_points", "ipf_feasible", "ipf_converged",
        "ipf_max_abs_residual", "low_power_warning", "caveat_en", "caveat_bg",
        "loo_rows", "ipf_residuals", "grid",
    }
    assert expected_keys <= set(body)
    assert body["evaluated_crossings"] == 5
    assert body["low_power_warning"] is False
    assert abs(body["best_beta"] - 0.08) <= 0.005

    # burgas_south_rezovo maps burgas_south crossing IDs cleanly
    resp_rez = client.post("/v1/calibrate/traffic", json={
        "region": "burgas_south_rezovo",
        "crossing_traffic": {"X027": 2500, "X045": 1000},
    })
    assert resp_rez.status_code == 200, resp_rez.text
    rez_body = resp_rez.json()
    assert rez_body["evaluated_crossings"] == 2
    assert rez_body["low_power_warning"] is True
    assert "X046" in rez_body["ipf_residuals"]

    # 422 validation errors
    assert client.post("/v1/calibrate/traffic", json={"crossing_traffic": {"X027": 2500}}).status_code == 422
    too_many = {f"X{i:03d}": 100 for i in range(1, 22)}
    assert client.post("/v1/calibrate/traffic", json={"crossing_traffic": too_many}).status_code == 422
    assert client.post("/v1/calibrate/traffic", json={"crossing_traffic": {"X027": 2500, "X999": 100}}).status_code == 422
    assert client.post("/v1/calibrate/traffic", json={"crossing_traffic": {"X027": -1, "X045": 100}}).status_code == 422
    assert client.post("/v1/calibrate/traffic", json={"crossing_traffic": {"X027": 200001, "X045": 100}}).status_code == 422
    assert client.post("/v1/calibrate/traffic", json={"region": "unknown_reg", "crossing_traffic": {"X027": 100, "X045": 100}}).status_code == 422

    # Scenario endpoint cache isolation between calibrate_counts=False and calibrate_counts=True
    base_req = {
        "region": "burgas_south_rezovo",
        "crossings": ["X027", "X045"],
        "hours": 24,
        "crossing_traffic": {"X027": 2500, "X045": 1000},
        "draws": 0,
    }
    r_false = client.post("/v1/costs/scenario", json=base_req).json()
    r_true = client.post("/v1/costs/scenario", json={**base_req, "calibrate_counts": True}).json()
    assert r_false["run"]["run_id"] != r_true["run"]["run_id"]
    assert "ipf_calibration" not in r_false["components"]["C1_detour_delay"]["od"]
    assert r_true["components"]["C1_detour_delay"]["od"]["ipf_calibration"]["feasible"] is True


def test_evidence_ledger_on_scenario_and_compare_responses(client):
    # 1. EMSR738 scenario with evidence_only buffer rerun
    emsr = client.post("/v1/costs/scenario", json={
        "region": "emsr738",
        "event_id": "EMSR738",
        "traffic_mode": "road_class_default",
        "draws": 0,
    }).json()
    ledger_s2 = emsr["evidence_ledger"]
    assert ledger_s2["kind"] == "scenario"
    assert ledger_s2["counts"] == {"observed": 0, "derived": 1, "assumed": 2, "unknown": 0}
    assert ledger_s2["closure_shares"] == {"observed": 0.0, "derived": 0.333, "assumed": 0.667}
    assert 1 <= len(ledger_s2["top_leverage_actions"]) <= 3
    prio_rank = {"high": 0, "medium": 1, "low": 2}
    ranks = [prio_rank[a["priority"]] for a in ledger_s2["top_leverage_actions"]]
    assert ranks == sorted(ranks)
    for act in ledger_s2["top_leverage_actions"]:
        assert {"priority", "title_en", "title_bg", "detail_en", "detail_bg"} == set(act)
        assert act["title_en"] and act["title_bg"] and act["detail_en"] and act["detail_bg"]
    joined_s2 = " ".join(a["detail_en"] for a in ledger_s2["top_leverage_actions"])
    assert "X059" in joined_s2 and "X061" in joined_s2

    # 2. Unknown-traffic scenario -> high-priority traffic count action
    unk = client.post("/v1/costs/scenario", json={"crossings": ["X027"], "hours": 24, "draws": 0}).json()
    l_unk = unk["evidence_ledger"]
    assert l_unk["closure_shares"] == {"observed": 0.0, "derived": 0.0, "assumed": 1.0}
    assert l_unk["top_leverage_actions"][0]["priority"] == "high"
    assert "traffic" in l_unk["top_leverage_actions"][0]["title_en"].lower()

    # 3. No-closure scenario -> all closure_shares == 0.0
    empty = client.post("/v1/costs/scenario", json={"crossings": [], "hours": 24, "journeys": 1000, "draws": 0}).json()
    assert empty["evidence_ledger"]["closure_shares"] == {"observed": 0.0, "derived": 0.0, "assumed": 0.0}

    # 4. Compare default & near-tie & missing-input
    cmp_near = client.post("/v1/costs/compare", json={"daily_isolation_eur_per_person": 10.0, "mc_draws": 60}).json()
    l_cmp = cmp_near["evidence_ledger"]
    assert l_cmp["kind"] == "compare"
    assert l_cmp["counts"]["assumed"] == 2
    assert l_cmp["closure_shares"] == {"observed": 0.0, "derived": 0.0, "assumed": 1.0}
    assert 1 <= len(l_cmp["top_leverage_actions"]) <= 3
    cmp_ranks = [prio_rank[a["priority"]] for a in l_cmp["top_leverage_actions"]]
    assert cmp_ranks == sorted(cmp_ranks)
    assert "Recommended" not in str(cmp_near)
    joined_cmp = " ".join(a["title_en"] + " " + a["detail_en"] for a in l_cmp["top_leverage_actions"])
    assert "Road A daily traffic" in joined_cmp
    assert "Spearman" in joined_cmp

    cmp_missing = costs.compare_repair_options(journeys_a=None, mc_draws=0)
    assert cmp_missing["evidence_ledger"]["counts"]["unknown"] >= 2
    assert cmp_missing["evidence_ledger"]["top_leverage_actions"][0]["priority"] == "high"

    # 5. Scenario with tight threshold crossing near 30 min surfaces threshold action
    facilities = [
        {"name": "Near care", "node": 1, "lat": 42, "lon": 27.01, "tier": "life_critical"},
        {"name": "Other care", "node": 2, "lat": 42, "lon": 27.02, "tier": "life_critical"},
    ]
    net_thresh = network.Network({
        "region": "threshold-case",
        "nodes": [[42, 27], [42, 27.01], [42, 27.02]],
        "edges": [
            {"a": 0, "b": 1, "min": 29.9, "oneway": False, "road": "A"},
            {"a": 0, "b": 2, "min": 30.1, "oneway": False, "road": "B"},
        ],
        "crossings": [], "hospitals": [], "services": facilities,
        "places": [{"name": "Village", "node": 0, "population": 50}],
    })
    fp_t = flood.from_closures(net_thresh, [], duration_hours=24)
    fp_t.closed_facilities = [facilities[0]]
    res_t = costs.evaluate(net_thresh, fp_t, journeys=1000, draws=0)
    assert any("Village" in a["title_en"] and "30" in a["title_en"] for a in res_t["evidence_ledger"]["top_leverage_actions"])
