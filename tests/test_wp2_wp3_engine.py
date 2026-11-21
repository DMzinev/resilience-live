"""Tests for WP2 (joint A+B closure, Monte Carlo option win probability, multi-crew/budget repair scheduling)."""
import time

import pytest

from app import costs, repair_plan


def test_dynamic_ab_exposes_joint_closure_interaction():
    frozen = costs.compare_repair_options()
    assert frozen["joint_closure_interaction"] is None

    dyn = costs.compare_repair_options(region="burgas_south", crossing_a="X027", crossing_b="X045")
    ji = dyn["joint_closure_interaction"]
    assert ji is not None
    assert ji["isolated_pop_joint_ab"] >= max(ji["isolated_pop_a"], ji["isolated_pop_b"])
    assert isinstance(ji["additional_settlements_joint_ab"], list)
    assert ji["synergy_extra_isolated_pop"] >= 0


def test_compare_monte_carlo_determinism_and_preserved_defaults(client):
    res1 = costs.compare_repair_options(mc_draws=200)
    res2 = costs.compare_repair_options(mc_draws=200)
    opts1 = {o["option"]: o for o in res1["options"]}
    opts2 = {o["option"]: o for o in res2["options"]}

    # Deterministic base values must remain untouched.
    assert opts1[0]["science_indirect_breakdown"]["comprehensive_indirect_eur"] == 2_358_970
    assert opts1[1]["science_indirect_breakdown"]["comprehensive_indirect_eur"] == 1_352_903
    assert opts1[2]["science_indirect_breakdown"]["comprehensive_indirect_eur"] == 2_075_680
    assert opts1[3]["science_indirect_breakdown"]["comprehensive_indirect_eur"] == 946_886
    assert opts1[3]["total_indirect_eur"] == 584_913

    for k in (0, 1, 2, 3):
        assert opts1[k]["monte_carlo"] == opts2[k]["monte_carlo"]
        mc = opts1[k]["monte_carlo"]
        assert mc["draws"] == 200
        assert mc["p10_eur"] <= mc["p50_eur"] <= mc["p90_eur"]

    wp_sum = sum(res1["comparison"]["win_probabilities"].values())
    assert wp_sum == pytest.approx(1.0, abs=0.01)
    assert opts1[0]["win_probability"] == 0.0
    assert opts1[3]["win_probability"] > 0.9

    # Zero draws disables Monte Carlo cleanly; invalid draw counts raise ValueError.
    no_mc = costs.compare_repair_options(mc_draws=0)
    assert no_mc["options"][0]["monte_carlo"] is None
    assert no_mc["comparison"]["mc_draws"] == 0
    with pytest.raises(ValueError):
        costs.compare_repair_options(mc_draws=2001)

    # HTTP route wires mc_draws properly.
    api = client.post("/v1/costs/compare", json={"mc_draws": 100})
    assert api.status_code == 200
    assert api.json()["comparison"]["mc_draws"] == 100


def test_repair_plan_multicrew_budget_and_hospitals_first(client):
    t0 = time.perf_counter()
    seq1 = repair_plan.plan_repairs(region="gabrovo", crews=1)
    seq3 = repair_plan.plan_repairs(region="gabrovo", crews=3)
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.8

    assert seq3["totals"]["funded_units"] == seq1["totals"]["funded_units"] == 187
    assert seq3["totals"]["finish_day"] < seq1["totals"]["finish_day"] / 2.5
    assert seq3["totals"]["speedup_vs_single_crew"] > 2.5
    assert seq1["harm_curve"][0]["harm"] == 1.0
    assert seq3["harm_curve"][-1]["harm"] == 0.0

    for curve in (seq1["harm_curve"], seq3["harm_curve"]):
        for a, b in zip(curve, curve[1:]):
            assert b["day"] >= a["day"]
            assert b["harm"] <= a["harm"]

    # Budget constraint caps cost and reports deferred sections.
    budgeted = repair_plan.plan_repairs(region="gabrovo", crews=2, budget_eur=2_000_000)
    assert budgeted["totals"]["total_funded_cost_eur"] <= 2_000_000
    assert budgeted["totals"]["deferred_count"] > 0
    assert len(budgeted["deferred_units"]) == budgeted["totals"]["deferred_count"]
    assert budgeted["harm_curve"][-1]["harm"] > 0.0

    # hospitals_first schedules every hospital-impacting section ahead of non-hospital ones.
    hosp = repair_plan.plan_repairs(region="gabrovo", crews=3, hospitals_first=True)
    saw_non_hosp = False
    for row in hosp["sequence"]:
        if row["hosp_cut"]:
            assert not saw_non_hosp
        else:
            saw_non_hosp = True
    assert hosp["totals"]["days_to_restore_all_hospitals"] <= seq3["totals"]["days_to_restore_all_hospitals"]

    # API route + validation.
    ok = client.post("/v1/repair/plan", json={"region": "gabrovo", "crews": 3, "budget_eur": 3_000_000, "hospitals_first": True})
    assert ok.status_code == 200
    assert ok.json()["crews"] == 3
    assert ok.json()["totals"]["total_funded_cost_eur"] <= 3_000_000

    assert client.post("/v1/repair/plan", json={"region": "gabrovo", "crews": 0}).status_code == 422
    assert client.post("/v1/repair/plan", json={"region": "gabrovo", "crews": 11}).status_code == 422
    assert client.post("/v1/repair/plan", json={"region": "gabrovo", "budget_eur": -1}).status_code == 422
    assert client.post("/v1/repair/plan", json={"region": "nowhere", "crews": 1}).status_code == 422
